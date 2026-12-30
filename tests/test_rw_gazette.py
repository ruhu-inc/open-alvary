"""Rwanda's Official Gazette split into languages, instruments and articles, and checked across the
three languages. The pages are built here, word by word, in the layout the Gazette prints; some law
numbers, titles and signing officials are as the Gazette prints them."""

from ingestion import rw_gazette as RG
from schema.jurisdictions import registry

WIDTH, HEIGHT = 842.0, 595.0
COLUMNS = [(70.0, 290.0), (300.0, 520.0), (530.0, 770.0)]


def page(*columns: list[str], header: str | None = None, top: float = 70.0) -> dict:
    """A landscape page: each column a list of printed lines, 14 pt apart; a blank line opens a
    paragraph gap. The running header sits centred above the middle column."""
    words = []

    def put(text, x, y):
        for word in text.split():
            width = 5.0 * len(word)
            words.append({"xmin": x, "ymin": y, "xmax": x + width, "ymax": y + 10, "text": word})
            x += width + 4

    if header:
        put(header, 330.0, 30.0)
    for (x0, _), lines in zip(COLUMNS, columns, strict=False):
        y = top
        for line in lines:
            if line:
                put(line, x0, y)
            y += 14
    return {"width": WIDTH, "height": HEIGHT, "words": words}


def law(rw_articles: list[str], en_articles: list[str], fr_articles: list[str]) -> list[dict]:
    first = page(
        [
            "ITEGEKO N° 009/2026 RYO KU WA",
            "12/03/2026 RIGENGA INGERO",
            "ISHAKIRO",
            "Ingingo ya mbere: Icyo iri tegeko",
            "rigamije",
        ],
        [
            "LAW N° 009/2026 OF 12/03/2026",
            "GOVERNING EXAMPLES",
            "TABLE OF CONTENTS",
            "Article One: Purpose of this Law",
        ],
        [
            "LOI N° 009/2026 DU 12/03/2026",
            "RÉGISSANT LES EXEMPLES",
            "TABLE DES MATIÈRES",
            "Article premier : Objet de la présente loi",
        ],
        header="Official Gazette n° 11 Bis of 16/03/2026",
    )
    body = page(
        ["ITEGEKO N° 009/2026 RYO KU WA", "12/03/2026 RIGENGA INGERO", "Twebwe, EXAMPLE Name,", *rw_articles],
        ["LAW N° 009/2026 OF 12/03/2026", "GOVERNING EXAMPLES", "We, EXAMPLE Name,", *en_articles],
        ["LOI N° 009/2026 DU 12/03/2026", "RÉGISSANT LES EXEMPLES", "Nous, EXAMPLE Name,", *fr_articles],
        header="Official Gazette n° 11 Bis of 16/03/2026",
    )
    return [first, body]


RW = [
    "",
    "Ingingo ya mbere: Icyo iri tegeko",
    "",
    "Iri tegeko rigena ingero.",
    "",
    "Ingingo ya 2: Igihe",
    "",
    "Ritangira.",
]
EN = [
    "",
    "Article One: Purpose",
    "",
    "This Law governs examples.",
    "",
    "Article 2: Commencement",
    "",
    "It begins.",
]
FR = [
    "",
    "Article premier : Objet",
    "",
    "La présente loi régit.",
    "",
    "Article 2 : Entrée en vigueur",
    "",
    "Elle entre.",
]


def test_an_underlined_label_a_little_off_the_line_stays_on_its_line():
    words = [
        {"xmin": 70, "ymin": 100, "xmax": 120, "ymax": 110, "text": "Ubushya"},
        {"xmin": 124, "ymin": 100, "xmax": 190, "ymax": 110, "text": "bw’ubuvumbuzi"},
        {"xmin": 10, "ymin": 97, "xmax": 50, "ymax": 108.5, "text": "Ingingo"},  # underlined: set higher
        {"xmin": 52, "ymin": 97, "xmax": 60, "ymax": 108.5, "text": "ya"},
        {"xmin": 62, "ymin": 97, "xmax": 68, "ymax": 108.5, "text": "6:"},
        {"xmin": 10, "ymin": 114, "xmax": 60, "ymax": 124, "text": "Ingingo"},
    ]
    lines = RG.lines_of(words)
    assert [line["text"] for line in lines] == ["Ingingo ya 6: Ubushya bw’ubuvumbuzi", "Ingingo"]


def test_a_parallel_page_gives_three_languages_and_sets_the_running_header_apart():
    split = RG.split_page(
        page(
            ["Ingingo ya mbere: Icyo", "Iri tegeko rigena ikigo kandi", "mu Rwanda na ku"],
            ["Article One: Purpose", "This Law determines the", "institution and the"],
            ["Article premier : Objet", "La présente loi porte", "création de la et des"],
            header="Official Gazette n° 11 Bis of 16/03/2026",
        ),
        7,
    )
    table = RG.split_page(page(*[["Amazina mu Rwanda na Kigali ya ku kandi"]] * 3), 8)
    assert table["layout"] == "3_columns"  # three columns in one language: a table, not the three versions
    assert split["layout"] == "parallel"
    assert [c["language"] for c in split["columns"]] == ["rw", "en", "fr"]
    assert [f["text"] for f in split["furniture"]] == ["Official Gazette n° 11 Bis of 16/03/2026"]
    assert split["columns"][1]["lines"][0]["text"] == "Article One: Purpose"


def test_an_issue_gives_each_instrument_once_with_its_title_number_date_and_pages_in_each_language():
    issue = RG.streams(RG.split_issue(law(RW, EN, FR)))
    found = RG.instruments(issue)
    assert len(found) == 1  # the title printed again over the body is the same law
    law_found = found[0]
    assert (law_found["kind"], law_found["number"], law_found["date"]) == ("law", "009/2026", "2026-03-12")
    assert law_found["versions"]["en"]["title"] == "LAW N° 009/2026 OF 12/03/2026 GOVERNING EXAMPLES"
    assert law_found["versions"]["fr"]["pages"] == [1, 2]
    constitution = [
        {"text": "ITEGEKO NSHINGA RYA", "page": 2, "x0": 0, "x1": 1, "y0": 0, "y1": 1},
        {"text": "REPUBULIKA Y’U RWANDA RYO MU", "page": 2, "x0": 0, "x1": 1, "y0": 1, "y1": 2},
    ]
    assert RG.openings(constitution, "rw")[0]["kind"] == "constitution"


def test_a_constitution_heading_names_the_republic_in_kinyarwanda_as_in_english_and_french():
    def lines(*texts):
        return [{"text": t, "page": 1, "x0": 0, "x1": 1, "y0": k, "y1": k + 1} for k, t in enumerate(texts)]

    assert RG.openings(lines("ITEGEKO NSHINGA RYA REPUBULIKA Y’U RWANDA"), "rw")[0]["kind"] == "constitution"
    assert (
        RG.openings(lines("ITEGEKO NSHINGA", "RYA REPUBULIKA Y’U RWANDA"), "rw")[0]["kind"] == "constitution"
    )
    # A treaty's article on federal states, and a treaty's "constitution and other laws" (a UNESCO
    # convention, an agreement with Mozambique) were read as constitutions before 2026-11-18.
    assert RG.openings(lines("ITEGEKO NSHINGA RYA LETA ZISHYIZE", "HAMWE CYANGWA ZITANDUKANYE"), "rw") == []
    assert RG.openings(lines("ITEGEKO NSHINGA N'ANDI MATEGEKO", "KU RUHANDE RWA REPUBULIKA YA"), "rw") == []
    amendment = "IVUGURURA N° 02 RYO KUWA 08/12/2005 RY’ITEGEKO NSHINGA RYA REPUBULIKA Y’U"
    assert RG.openings(lines(amendment, "RWANDA RYO KUWA 04 KAMENA 2003"), "rw")[0]["kind"] == "constitution"


def test_a_version_leaves_its_contents_where_a_narrow_column_wraps_its_preamble_or_title():
    # Ministerial Order n° 008/26/10/TC (Gazette n° Special of 25/09/2026): in the English and French
    # columns the title printed again and the minister's line each wrap; before 2026-11-18 neither was
    # read, the version never left its contents, and each article of its body was one more entry of it.
    def lines(*texts, page=1):
        return [
            {"text": t, "page": page, "x0": 0, "x1": 1, "y0": 20 * k, "y1": 20 * k + 10}
            for k, t in enumerate(texts)
        ]

    head = lines("MINISTERIAL ORDER Nº 008/26/10/TC OF 24/09/2026 ON EXAMPLES", "TABLE OF CONTENTS")
    contents = lines("Article One: Purpose", "Article 2: Entry into force", page=1)
    wrapped_title = lines(
        "MINISTERIAL ORDER Nº",
        "008/26/10/TC OF 24/09/2026",
        "ON EXAMPLES",
        "The Minister of Finance and Economic",
        "Planning;",
        "ORDERS:",
        page=2,
    )
    body = lines("Article One: Purpose", "This Order sets examples.", "Article 2: Entry into force", page=3)
    nodes = RG.structure(head + contents + wrapped_title + body, "en")
    articles = [(n["kind"], n["page"]) for n in nodes if n.get("article")]
    assert articles == [("list_item", 1), ("list_item", 1), ("heading", 3), ("heading", 3)]

    no_title = lines("The Minister of Finance and Economic", "Planning;", "ORDERS:", page=2)
    nodes = RG.structure(head + contents + no_title + body, "en")
    assert [n["kind"] for n in nodes if n.get("article") and n["page"] == 3] == ["heading", "heading"]

    enacting_only = lines("Having regard to the examples;", "ORDERS:", page=2)
    nodes = RG.structure(head + contents + enacting_only + body, "en")
    assert [n["kind"] for n in nodes if n.get("article") and n["page"] == 3] == ["heading", "heading"]


def test_each_language_version_has_its_contents_preamble_and_articles_and_they_align():
    issue = RG.streams(RG.split_issue(law(RW, EN, FR)))
    entry = RG.instruments(issue)[0]
    versions = {
        language: RG.structure(issue[language][v["start"] : v["end"]], language)
        for language, v in entry["versions"].items()
    }
    english = versions["en"]
    contents = [n for n in english if n["kind"] == "list_item"]
    assert contents[0]["marker"] == "Article One:" and contents[0]["article"] == "1"
    articles = [n for n in english if n["kind"] == "heading" and n.get("article")]
    assert [(n["marker"], n["text"]) for n in articles] == [
        ("Article One:", "Purpose"),
        ("Article 2:", "Commencement"),
    ]
    assert any(n["kind"] == "paragraph" and n["text"] == "This Law governs examples." for n in english)
    assert RG.alignment(versions) == {
        "articles": {"rw": 2, "en": 2, "fr": 2},
        "aligned": True,
        "differences": {},
    }


def test_an_article_missing_from_one_language_and_a_slip_in_a_heading_are_flagged_for_the_reviewer():
    rw = [
        "",
        "Ingingoya mbere: Icyo iri tegeko",
        "",
        "Iri tegeko rigena ingero.",
        "",
        "Ingingo ya 3: Ivanwaho",
        "",
        "Ni",
    ]
    en = [*EN, "", "Article 3: Repeal", "", "Repealed."]
    fr = [*FR, "", "Article 3 : Abrogation", "", "Abrogé."]
    issue = RG.streams(RG.split_issue(law(rw, en, fr)))
    entry = RG.instruments(issue)[0]
    versions = {
        language: RG.structure(issue[language][v["start"] : v["end"]], language)
        for language, v in entry["versions"].items()
    }
    assert RG.alignment(versions)["differences"] == {
        "en": {"missing": [], "extra": ["2"], "count": 3},
        "fr": {"missing": [], "extra": ["2"], "count": 3},
    }
    RG.flag_differences(versions)
    reading = RG.reading(versions["rw"], {}, "0" * 64, {})
    flags = [f for p in reading["pages"] for f in p["flags"]]
    missing = next(f for f in flags if f["kind"] == "not_aligned")
    assert missing["missing"] == "2" and missing["severity"] == "high" and missing["compare"]
    assert missing["checks"] == {
        "English": "Article 2: Commencement",
        "French": "Article 2 : Entrée en vigueur",
    }
    slip = next(f for f in flags if f["kind"] == "heading_form")
    assert slip["primary"] == "Ingingoya mbere:" and slip["severity"] == "low"
    # Flags point at words as the editor counts them: each unit's number, then its text.
    body = next(p for p in reading["pages"] if p["page"] == 2)
    units = [n for n in body["nodes"] if n["kind"] != "furniture"]
    words = [w for u in units for w in (u.get("marker", "").split() + u["text"].split())]
    assert words[slip["tokens"][0]] == "Ingingoya" and words[missing["tokens"][0]] == "Ingingo"
    assert reading["summary"]["flags"] == {"high": 1, "medium": 0, "low": 1}


def test_spoken_dates_in_every_form_the_gazette_prints():
    assert RG.spoken_date("in its sitting of 04 December 2023;") == "2023-12-04"
    assert RG.spoken_date("in its session of March 4 th , 2005;") == "2005-03-04"
    assert RG.spoken_date("mu nama yawo yo ku wa 08 Gicurasi 2026") == "2026-05-08"


def test_signatories_are_read_whether_the_office_is_printed_before_or_after_the_name():
    newer = [
        "Kigali, 12/03/2026",
        "(Sé)",
        "EXAMPLE Name",
        "Perezida wa Repubulika",
        "President of the Republic",
        "Président de la République",
        "(Sé)",
        "Dr SAMPLE Name",
        "Minisitiri w’Intebe",
        "Prime Minister",
        "Premier Ministre",
        "Seen and sealed with the Seal of the Republic:",
        "(Sé)",
        "OTHER Name",
        "Minister of Justice and Attorney General",
    ]
    assert RG.signatories(newer) == {
        "promulgated": "EXAMPLE Name, President of the Republic",
        "countersigned": "Dr SAMPLE Name, Prime Minister",
        "sealed": "OTHER Name, Minister of Justice and Attorney General",
    }
    older = [
        "Kigali, on 20/10/2005",
        "The President of the Republic",
        "EXAMPLE Name",
        "(sé)",
        "The Prime Minister",
        "SAMPLE Name",
        "(sé)",
        "The Minister of Education",
        "Prof. THIRD Name",
        "(sé)",
        "Seen and sealed with the Seal of the Republic:",
        "The Minister of Justice",
        "OTHER Name",
        "(sé)",
    ]
    assert RG.signatories(older) == {
        "promulgated": "EXAMPLE Name, President of the Republic",
        "countersigned": "SAMPLE Name, Prime Minister",
        "sealed": "OTHER Name, Minister of Justice",
    }


def read_law() -> tuple[dict, dict, dict]:
    """What the reader suggests for the invented law printed in issue n° 11 Bis of 16/03/2026, whose
    English version states the language it was adopted in and when it comes into force: its details,
    and apart from them its legal facts and what is inferred rather than printed for its step."""
    en = [
        "",
        "Article One: Purpose of this Law",
        "",
        "This Law governs examples.",
        "",
        "Article 2: Language provision",
        "",
        "This Law was drafted in English,",
        "considered and adopted in",
        "Ikinyarwanda.",
        "",
        "Article 3: Commencement",
        "",
        "This Law comes into force on",
        "the date of its publication.",
        "Kigali, 12/03/2026",
        "(Sé)",
        "EXAMPLE Name",
        "President of the Republic",
    ]
    pages = law(RW, en, FR)
    pages[1]["words"] += page(
        [], ["The Chamber of Deputies, in", "its sitting of 20 February", "2026;"], [], top=40
    )["words"]  # the sitting, printed above the preamble
    issue_streams = RG.streams(RG.split_issue(pages))
    entry = RG.instruments(issue_streams)[0]
    lines = {
        language: issue_streams[language][v["start"] : v["end"]] for language, v in entry["versions"].items()
    }
    return RG.suggest(lines, entry, {"date": "2026-03-16", "number": 11, "bis": True})


def test_a_law_suggests_its_record_details_from_the_text_and_the_issue():
    values, legal, inferred, evidence = read_law()
    # Cited in sentence case; the full title as printed (2026-11-16).
    assert values["identity.title"] == "Law n° 009/2026 of 12/03/2026 governing examples"
    assert values["identity.citation"] == values["identity.title"]
    assert values["identity.full_title"] == "LAW N° 009/2026 OF 12/03/2026 GOVERNING EXAMPLES"
    # Each value with the words and page it is read from (2026-10-29).
    assert evidence["step:promulgated.date"] == {
        "value": "2026-03-12",
        "page": 2,
        "evidence": "Kigali, 12/03/2026",
    }
    assert evidence["identity.number.value"]["evidence"].startswith("LAW N° 009/2026")
    assert values["identity.number.printed"] == "Law n° 009/2026" and values["identity.year"] == "2026"
    assert values["step:adopted:deputies.date"] == "2026-02-20"
    assert values["step:promulgated.date"] == "2026-03-12"  # the President signs under "Kigali, 12/03/2026"
    assert values["step:promulgated.person"] == "EXAMPLE Name, President of the Republic"
    assert "issued_by" not in values  # no enacting words printed here: never taken from the kind
    assert values["publication.date"] == "2026-03-16" and values["publication.number"] == "11 Bis"
    # The Gazette's publisher as Rwanda's reviewed profile names it, not typed in the reader.
    [gazette] = registry()["rw"].gazettes
    assert values["publication.publisher"] == gazette.publisher
    assert (
        gazette.publisher == "Ministry of Justice, Quality Assurance and Official Gazette Directorate General"
    )
    assert values["text.summary.text"] == "This Law governs examples."
    # Legal facts are suggested apart, each with the words that state it and their page; the record's
    # own fields stay empty until a reviewer chooses (owner decision 2026-10-21).
    assert [e["language"] for e in values["expressions"]] == ["rw", "en", "fr"]
    assert not any("authority" in e for e in values["expressions"])
    assert "step:commenced.date" not in values and "profile.commencement" not in values
    adopted = "This Law was drafted in English, considered and adopted in Ikinyarwanda."
    assert legal["expressions"]["authority"] == {
        "rw": {"value": "authoritative", "page": 2, "evidence": adopted},
        "en": {"value": "official_translation", "page": 2, "evidence": adopted},
        "fr": {"value": "official_translation", "page": 2, "evidence": adopted},
    }
    # The sentence that says it, not the signatures its paragraph runs on into.
    in_force = {"page": 2, "evidence": "This Law comes into force on the date of its publication."}
    assert legal["step:commenced.date"] == {"value": "2026-03-16", **in_force}
    assert legal["profile.commencement"] == {"value": "on_publication", **in_force}


def test_what_is_inferred_rather_than_printed_for_its_step_is_only_suggested_with_its_words():
    """The Gazette prints one date above the three signatures: the President's date of promulgation is
    filled in, but the Prime Minister's countersignature and the Minister of Justice's seal carry no date
    of their own. A preamble that names only the Chamber of Deputies' sitting does not say the Senate did
    not sit. Each is suggested with the words it rests on and their page, never filled in."""
    values, _, inferred, _ = read_law()
    kigali = {"value": "2026-03-12", "page": 2, "evidence": "Kigali, 12/03/2026"}
    assert inferred["step:countersigned.date"] == inferred["step:sealed.date"] == kigali
    assert "step:countersigned.date" not in values and "step:sealed.date" not in values
    assert inferred["step:adopted:senate.date"] == {
        "absent": "not_applicable",
        "page": 2,
        "evidence": "The Chamber of Deputies, in its sitting of 20 February 2026;",
    }
    assert "step:adopted:senate.date" not in values


def test_who_adopted_a_law_is_read_from_its_enacting_words_never_from_its_kind():
    def lines(*texts):
        return [{"text": text, "page": 3, "x0": 0, "y0": 10 + 14 * i, "x1": 200, "y1": 20 + 14 * i}
                for i, text in enumerate(texts)]  # fmt: skip

    entry = {"kind": "law", "number": "03/99", "date": "1999-03-12", "versions": {"en": {"title": "LAW"}}}

    def issued_by(*texts):
        preamble = lines("We, EXAMPLE Name,", "President of the Republic;", *texts)
        return RG.suggest({"en": preamble}, entry, {})[0]

    assert issued_by("THE PARLIAMENT HAS ADOPTED AND WE SANCTION,")["issued_by"] == "Parliament"
    older = issued_by("THE TRANSITIONAL NATIONAL ASSEMBLY HAD ADOPTED AND", "WE SANCTION, PROMULGATE")
    assert older["issued_by"] == "Transitional National Assembly"
    assert "issued_by" not in issued_by("This Law governs examples.")  # not printed: not filled in


def test_a_legal_fact_is_suggested_only_with_the_words_that_state_it():
    paragraphs = [
        {"page": 4, "text": "Nothing here."},
        {
            "page": 5,
            "text": "Law n° 1/2001 is repealed. This Law comes into force on\nthe date of its publication.",
        },
    ]
    assert RG.stated(paragraphs, RG.IN_FORCE_ON_PUBLICATION) == {
        "page": 5,
        "evidence": "This Law comes into force on the date of its publication.",
    }
    assert RG.stated(paragraphs[:1], RG.IN_FORCE_ON_PUBLICATION) is None  # nothing to quote: no suggestion
    run_on = [{"page": 6, "text": "This Law comes into force on the date of its publication " + "and " * 120}]
    assert RG.stated(run_on, RG.IN_FORCE_ON_PUBLICATION) is None  # no sentence short enough to quote


def test_numbered_items_within_an_article_keep_their_numbers():
    lines = [
        {"text": "We, EXAMPLE Name,", "page": 1, "x0": 0, "y0": 10, "x1": 100, "y1": 20},
        {"text": "Ingingo ya 2: Ibisobanuro", "page": 1, "x0": 0, "y0": 40, "x1": 100, "y1": 50},
        {"text": "1º “Ishuri” ni urwego;", "page": 1, "x0": 0, "y0": 70, "x1": 100, "y1": 80},
        {"text": "rutanga inyigisho;", "page": 1, "x0": 0, "y0": 82, "x1": 100, "y1": 92},
        {"text": "2° “Ikigo” ni urwego.", "page": 1, "x0": 0, "y0": 110, "x1": 100, "y1": 120},
        {"text": "(a) is an orphan;", "page": 1, "x0": 0, "y0": 140, "x1": 100, "y1": 150},
    ]
    items = [n for n in RG.structure(lines, "rw") if n["kind"] == "list_item"]
    assert [(n["marker"], n["text"]) for n in items] == [
        ("1º", "“Ishuri” ni urwego; rutanga inyigisho;"),
        ("2°", "“Ikigo” ni urwego."),
        ("(a)", "is an orphan;"),
    ]


def test_a_wrapped_number_in_a_sentence_is_not_an_item_and_a_raised_o_is_an_ordinal():
    lines = [
        {"text": "We, EXAMPLE Name,", "page": 1, "x0": 0, "y0": 10, "x1": 100, "y1": 20},
        {"text": "Article 2: Option", "page": 1, "x0": 0, "y0": 40, "x1": 100, "y1": 50},
        {
            "text": "The decision is irrevocable for a period of three",
            "page": 1,
            "x0": 0,
            "y0": 70,
            "x1": 100,
            "y1": 80,
        },
        {"text": "(3) years from the date of notice.", "page": 1, "x0": 0, "y0": 82, "x1": 100, "y1": 92},
    ]
    nodes = RG.structure(lines, "en")
    assert [n["kind"] for n in nodes][-1] == "paragraph"
    assert nodes[-1]["text"].endswith("three (3) years from the date of notice.")
    words = [
        {"xmin": 0, "ymin": 10, "xmax": 20, "ymax": 20, "text": "Loi"},
        {"xmin": 24, "ymin": 10, "xmax": 30, "ymax": 20, "text": "n"},
        {"xmin": 31, "ymin": 9, "xmax": 34, "ymax": 15, "text": "o"},
        {"xmin": 37, "ymin": 10, "xmax": 70, "ymax": 20, "text": "71/2024"},
    ]
    assert RG.lines_of(words)[0]["text"] == "Loi nº 71/2024"


def split_page_of(number: int, *columns: list[str]) -> dict:
    """A split page as the splitter gives it: one column per language list (or one, unlabelled)."""
    labels = list(RG.LANGUAGES) if len(columns) == 3 else ["en"]
    return {
        "page": number,
        "layout": "parallel" if len(columns) == 3 else "single",
        "furniture": [],
        "columns": [
            {
                "language": language,
                "x0": 0,
                "x1": 1,
                "lines": [
                    {"text": text, "x0": 0, "y0": 10 * k, "x1": 1, "y1": 10 * k + 8}
                    for k, text in enumerate(lines)
                ],
            }
            for language, lines in zip(labels, columns, strict=True)
        ],
    }


def test_an_annex_runs_from_its_formal_title_to_its_attestation_and_leaves_the_order_alone():
    split = [
        split_page_of(
            1,
            ["ITEKA RYA PEREZIDA N° 117/01"],
            ["PRESIDENTIAL ORDER N° 117/01"],
            ["ARRÊTÉ PRÉSIDENTIEL N° 117/01"],
        ),
        split_page_of(
            2,
            ["UMUGEREKA W’ITEKA RYA PEREZIDA"],
            ["ANNEX TO PRESIDENTIAL ORDER"],
            ["ANNEXE A L’ARRETE PRESIDENTIEL"],
        ),
        split_page_of(3, ["AIR SERVICES AGREEMENT"]),
        split_page_of(4, ["ANNEX I: ROUTE SCHEDULE"]),  # the agreement's own annex: the same annex goes on
        split_page_of(
            5,
            ["Bibonywe kugira ngo bishyirwe ku mugereka"],
            ["Seen to be annexed to Presidential Order"],
            ["Vu pour être annexé à l’Arrêté Présidentiel"],
        ),
        split_page_of(
            6,
            ["ITEKA RYA PEREZIDA N° 118/01"],
            ["PRESIDENTIAL ORDER N° 118/01"],
            ["ARRÊTÉ PRÉSIDENTIEL N° 118/01"],
        ),
    ]
    roles = RG.annex_pages(split)
    assert roles == {2: 1, 3: 1, 4: 1, 5: 1}
    streams = RG.streams(split, skip=set(roles))
    assert [line["page"] for line in streams["en"]] == [1, 6]
    annex = RG.annexes(split, roles)[0]
    assert annex["pages"] == [2, 3, 4, 5] and "AIR SERVICES AGREEMENT" in [
        x["text"] for x in annex["versions"]["en"]
    ]


def test_a_number_misprinted_over_the_contents_is_the_same_law_but_two_laws_with_bodies_stay_two():
    def lines(*texts):
        return [
            {"text": t, "page": 1 + k // 5, "x0": 0, "y0": k, "x1": 1, "y1": k + 1}
            for k, t in enumerate(texts)
        ]

    misprinted = lines(
        "LAW N° 066/2024 OF 26/06/2024 DETERMINING THE STATE FINANCES",
        "TABLE OF CONTENTS",
        "Article One: Revenue projections",
        "LAW N° 064/2024 OF 26/06/2024 DETERMINING THE STATE FINANCES",
        "We, EXAMPLE Name,",
        "Article One: Revenue projections",
    )
    found = RG.instruments({"rw": [], "en": misprinted, "fr": []})
    assert [(f["number"], f.get("also_printed_as")) for f in found] == [("064/2024", "066/2024")]
    assert found[0]["versions"]["en"]["start"] == 0
    two = lines(
        "LAW N° 043/2026 OF 03/09/2026 APPROVING THE RATIFICATION",
        "We, EXAMPLE Name,",
        "Article One: Approval",
        "LAW N° 044/2026 OF 03/09/2026 APPROVING THE RATIFICATION",
        "We, EXAMPLE Name,",
        "Article One: Approval",
    )
    assert [f["number"] for f in RG.instruments({"rw": [], "en": two, "fr": []})] == ["043/2026", "044/2026"]


def test_a_scanned_page_keeps_its_layout_and_takes_document_ais_words_with_differences_noted():
    lines = [
        {"text": "Desireux de promouvoir un systerne de", "page": 1, "x0": 0, "y0": 10, "x1": 1, "y1": 18},
        {
            "text": "transport adrien international ; d’une part",
            "page": 1,
            "x0": 0,
            "y0": 20,
            "x1": 1,
            "y1": 28,
        },
    ]
    better = "Désireux de promouvoir un système de transport aérien international ; d'une part ;"
    fixed = RG.correct_lines(lines, better)
    assert [line["text"] for line in fixed] == [
        "Désireux de promouvoir un système de",
        "transport aérien international ; d’une part ;",  # the printed apostrophe kept
    ]
    assert fixed[0]["differences"] == [
        ("Désireux", "Desireux", "OCR layer"),
        ("système", "systerne", "OCR layer"),
    ]
    assert fixed[1]["differences"] == [("aérien", "adrien", "OCR layer")]  # a lone ";" is not a difference
    nodes = RG.structure([{**line, "text": "We, EXAMPLE,"} for line in fixed[:1]] + fixed, "en")
    reading = RG.reading(nodes, {}, "0" * 64, {})
    flags = [f for page in reading["pages"] for f in page["flags"]]
    assert {f["kind"] for f in flags} == {"reading_differs", "accents_restored"}
    words = next(f for f in flags if f["kind"] == "reading_differs")
    assert "aérien" in words["primary"] and "Désireux" not in words["primary"]  # accents listed apart
    # Numbering only the OCR layer has (Document AI leaves it out) is kept; symbol noise is not.
    kept = RG.correct_lines([{"text": "a) les aéronefs ■ .:-", "page": 1}], "les aéronefs")
    assert kept[0]["text"] == "a) les aéronefs"


def test_document_ais_words_of_a_table_are_not_added_again_to_the_text_beside_it():
    # Invented: a contents page whose list is a table; Document AI reads the whole page, the table included.
    cell = lambda text: {"text": text, "row_span": 1, "col_span": 1}  # noqa: E731
    table = {
        "header_rows": [[cell(""), cell("Page")]],
        "body_rows": [[cell("Preamble"), cell("1")], [cell("Art. 1. Composition of the Union"), cell("1")]],
    }
    lines = [
        {"text": "TABLE OF CONTENTS", "page": 5, "x0": 0, "y0": 10, "x1": 1, "y1": 18},
        {"text": "", "table": table, "page": 5, "x0": 0, "y0": 20, "x1": 1, "y1": 60},
        {"text": "SECOND PART", "page": 5, "x0": 0, "y0": 70, "x1": 1, "y1": 78},
    ]
    better = "TABLE OF CONTENTS Page Preamble 1 Art. 1. Composition of the Union 1 SECOND PART"
    fixed = RG.correct_lines(lines, better)
    assert [line["text"] for line in fixed] == ["TABLE OF CONTENTS", "", "SECOND PART"]
    assert fixed[1] == lines[1]  # the table as it was read
    # Words Document AI has and our lines have not are still added where they stand.
    fixed = RG.correct_lines(
        lines, "TABLE OF CONTENTS Page Preamble 1 Art. 1. Composition of the Union 1 SECOND PART ends"
    )
    assert fixed[2]["text"] == "SECOND PART ends"


def test_a_scan_read_by_our_ocr_is_laid_out_like_a_text_layer_and_flagged_until_checked():
    from ingestion import gazette_layout

    page = {
        "width": 600.0,
        "height": 800.0,
        "words": [{"text": "noise", "xmin": 1, "ymin": 1, "xmax": 9, "ymax": 9}],
    }
    read = {"words": [{"text": "a)", "x0": 0.1, "y0": 0.5, "x1": 0.12, "y1": 0.52, "confidence": 0.99}]}
    placed = gazette_layout.from_ocr(read, page)
    assert placed["read_by"] == "ocr" and placed["width"] == 600.0
    assert placed["words"] == [
        {"xmin": 60.0, "ymin": 400.0, "xmax": 72.0, "ymax": 416.0, "text": "a)", "confidence": 0.99}
    ]
    # A page with no lines at all (no text layer, no OCR) cannot take a second reading's words.
    empty = {"page": 3, "layout": "single", "columns": [{"lines": []}]}
    assert RG.correct_page(empty, {"text": "Ingingo ya mbere", "nodes": []}) is empty
    nodes = [{"kind": "paragraph", "text": "Ingingo ya mbere", "page": 3}]
    flags = RG.reading(nodes, {}, "0" * 64, {}, one_reading={3})["pages"][0]["flags"]
    assert [f["kind"] for f in flags] == ["one_reading"]


def test_our_ocr_keeps_what_it_read_surely_and_takes_the_second_reading_where_it_was_unsure():
    """As printed: the Gazette's own slip ("chirurigicales") and its numbering stand; broken type
    the OCR was unsure of takes the Layout Parser's word; every difference names its reading."""
    words = [
        ("1°)", 0.99, 40),
        ("interventions", 0.99, 80),
        ("chirurigicales", 0.97, 200),
        ("amara.а...у.", 0.45, 330),
        ("yo", 0.99, 420),
    ]
    page_words = [
        {"text": t, "confidence": c, "xmin": x, "xmax": x + 60, "ymin": 100, "ymax": 110} for t, c, x in words
    ]
    lines = [{**line, "page": 1} for line in RG.lines_of(page_words)]
    assert lines[0]["doubtful"] == ["amara.а...у."]
    fixed = RG.correct_lines(lines, "interventions chirurgicales amafaranga yo")
    assert fixed[0]["text"] == "1°) interventions chirurigicales amafaranga yo"
    assert fixed[0]["differences"] == [
        ("chirurigicales", "chirurgicales", "Layout Parser"),
        ("amafaranga", "amara.а...у.", "OCR"),
    ]
    nodes = RG.structure(fixed, "fr")
    flags = [f for page in RG.reading(nodes, {}, "0" * 64, {})["pages"] for f in page["flags"]]
    differs = next(f for f in flags if f["kind"] == "reading_differs")
    assert differs["checks"] == {"Layout Parser": "chirurgicales", "OCR": "amara.а...у."}
    # The second reading taking a passage in another order adds nothing twice.
    two = RG.lines_of(
        [
            {"text": t, "confidence": 0.99, "xmin": x, "xmax": x + 50, "ymin": y, "ymax": y + 10}
            for t, x, y in [
                ("Iteka", 40, 100),
                ("rya", 100, 100),
                ("Arrêté", 40, 120),
                ("ministériel", 100, 120),
            ]
        ]
    )
    again = RG.correct_lines(two, "Arrêté ministériel Iteka rya")
    assert " ".join(line["text"] for line in again).split().count("Iteka") == 1


def test_running_headers_of_every_era_are_page_furniture_and_text_is_not():
    for header in [
        "J.O. n°9 du 1/5/2001 -24-",
        "J.O.n* special du 04/06/2003 -60-",  # the OCR's "n*" for n°
        "- 301 - J.O. n° 7 du 1er avril 1975.",
        "Official Gazette nº 15 of 13/04/2015",
        "Igazeti ya Leta n° 27 yo ku wa 05/07/2021",
        "- 52 -",
        "200",
    ]:
        assert RG.FURNITURE.match(header), header
    for text in [
        "Law n° 11/2001 of 8/2/2001 modifying the law of july 15, 1964",
        "Official Gazette of the Republic of Rwanda",
        "J.O. is the old name",
        "Ingingo ya 10",
    ]:
        assert not RG.FURNITURE.match(text), text


def test_older_headings_open_their_instrument_numbered_or_known_by_their_date():
    def opened(text, language):
        lines = [{"text": text, "page": 1}, {"text": "Le Ministre de l'Agriculture,", "page": 1}]
        return RG.openings(lines, language)

    decree = opened("DÉCRET-LOI N° 10/75 DU 11 MARS 1975 PORTANT ORGANISATION DE LA PRÉFECTURE", "fr")[0]
    assert (decree["kind"], decree["number"], decree["date"]) == ("decree_law", "10/75", "1975-03-11")
    dated = opened("LOI DU 19 FÉVRIER 1964 RELATIVE AUX SOINS MÉDICAUX", "fr")[0]
    assert (dated["kind"], dated["number"], dated["date"]) == ("law", "1964-02-19", "1964-02-19")
    assert opened("ORDONNANCE N° 53/351 DU 9 JUILLET 1959", "fr")[0]["kind"] == "ordinance"
    assert opened("ITEGEKO-TEKA N° 10/75 RYO KUWA 11 WERURWE 1975", "rw")[0]["kind"] == "decree_law"
    assert (
        opened("ITEKA RYA MINISTRI N° 1/71/Agri RYO KUWA 30 MARISI 1971", "rw")[0]["kind"]
        == "ministerial_order"
    )
    assert not opened("LOI DU PAYS", "fr")  # no number and no date: not a heading
    # A date in figures on older pages, and a number that only looks like one.
    assert RG._plain_date("J.O. N0 5-1.3.1964") == "1964-03-01"
    assert RG._plain_date("D.L N0 06-81-1981") is None


def test_a_file_whose_heading_is_not_known_is_one_instrument_named_as_its_source_lists_it():
    from ingestion import rwanda

    words = "Il est fixé des taxes rémunératoires de propagande et de diversification sur les cafés exportés"
    streams = {
        "fr": [{"text": words, "page": 1}, {"text": words, "page": 2}],
        "rw": [{"text": "Ingingo", "page": 1}],  # a stray line is not a language printed here
        "en": [],
    }
    title = rwanda.listing_title("8.7.22._TAXES_REMUNERATOIRES__DE_PROPAGANDE-J.O._N0_5-1.3.1971.pdf")
    assert title == "TAXES REMUNERATOIRES DE PROPAGANDE-J.O. N0 5-1.3.1971"
    [entry] = RG.whole_file(streams, "ministerial_order", "1-71", None, title)
    assert entry["title_from_listing"] and list(entry["versions"]) == ["fr"]
    assert entry["versions"]["fr"]["pages"] == [1, 2] and entry["versions"]["fr"]["end"] == 2


def test_unsure_ocr_words_left_out_are_a_low_flag_not_a_word_to_check():
    node = {
        "kind": "paragraph",
        "text": "The Prime Minister",
        "page": 1,
        "differences": [("", "possent Isage શ્રોE", "OCR"), ("Minister", "Mimster", "OCR")],
    }
    flags = RG.reading([node], {}, "0" * 64, {})["pages"][0]["flags"]
    kinds = {f["kind"]: f["severity"] for f in flags}
    assert kinds == {"unsure_words_dropped": "low", "reading_differs": "medium"}


def _lines(*pages: list[str]) -> list[dict]:
    """Lines laid out as printed: each page's lines 14 pt apart (a new paragraph each)."""
    return [
        {"text": text, "page": number, "x0": 0, "x1": 300, "y0": 20 * i, "y1": 20 * i + 10}
        for number, texts in enumerate(pages, 2)
        for i, text in enumerate(texts)
    ]


def test_a_treaty_reads_as_articles_on_their_own_pages_not_one_title():
    # RLRC's international instruments open on "PREAMBULE", not "Nous, …", and number articles
    # in Roman numerals: once read as one 14,000-character title on the first page (2,908 versions).
    lines = _lines(
        ["PREAMBULE", "Les États parties au présent Protocole,", "CONVAINCUS de l'importance des immunités,"],
        [
            "Article I: Définition",
            "Aux fins du présent protocole, « Fonctionnaire » signifie toute personne.",
        ],
        ["Article XIV : Entrée en vigueur", "Le présent Protocole entre en vigueur à sa signature."],
    )
    nodes = RG.structure(lines, "fr")
    assert {n["page"] for n in nodes} == {2, 3, 4}
    articles = [(n["article"], n["text"], n["page"]) for n in nodes if n.get("article")]
    assert articles == [("1", "Définition", 3), ("14", "Entrée en vigueur", 4)]
    assert not any(n.get("unusual") for n in nodes)


def test_a_title_never_runs_on_to_another_page():
    # Whatever opened the body went unrecognised: the title still ends with its page.
    lines = _lines(
        ["ITEKA RYA MINISITIRI N° 001 RYO KUWA 01/01/2020", "RIGENA IBIJYANYE N'IBINDI"],
        ["Ingingo ya mbere: Icyo iri teka rigamije", "Iri teka rigena ibijyanye n'ibindi."],
    )
    nodes = RG.structure(lines, "rw")
    assert nodes[0]["kind"] == "heading" and nodes[0]["page"] == 2 and "Ingingo" not in nodes[0]["text"]
    assert [n["article"] for n in nodes if n.get("article")] == ["1"]
    assert all(n["page"] == 3 for n in nodes[1:])


def _two_columns(left: list[str], right: list[str], centred: list[str] = ()) -> dict:
    """A portrait page with French on the left and Kinyarwanda on the right, as the older Gazette
    printed them, and lines centred across both (a signature, a date)."""
    width, height, words = 595.0, 842.0, []

    def put(text, x, y):
        for word in text.split():
            w = 5.0 * len(word)
            words.append({"xmin": x, "ymin": y, "xmax": x + w, "ymax": y + 10, "text": word})
            x += w + 4

    y = 60.0
    for a, b in zip(left, right, strict=False):
        put(a, 40.0, y)
        put(b, 310.0, y)
        y += 14
    for line in centred:
        put(line, 297.0 - 2.5 * len(line), y)
        y += 14
    return {"width": width, "height": height, "words": words}


def test_a_short_bilingual_page_under_a_centred_signature_keeps_its_two_languages():
    # A page of a few side-by-side lines under a centred signature (rw-decree-law-20-76) is split on
    # its own columns. (On the printed page its gutter is measured off-centre; borrowing the earlier
    # page's columns for it lost thousands of orders elsewhere, so that page is left to the reviewer.)
    # Lines of up to 40 characters: each column's half of the page, as printed.
    fr = ["Le présent décret-loi sort ses effets", "à la date de sa signature et de la loi"]
    rw = ["Iri tegeko-teka ritangira gukurikizwa", "ku munsi ryashyiriweho umukono na ya"]
    first = _two_columns(
        ["Décret-loi n° 20/76 du 20 avril 1976", *fr * 8],
        ["Itegeko-teka nº 20/76 ryo kuwa 20 mata", *rw * 8],
    )
    second = _two_columns(fr, rw, centred=["Kigali, le 20 avril 1976.", "HABYARIMANA J."])
    pages = RG.split_issue([first, second])
    assert [c["language"] for c in pages[1]["columns"]] == ["fr", "rw"]
    left, right = (" ".join(line["text"] for line in c["lines"]) for c in pages[1]["columns"])
    assert "ritangira gukurikizwa" in right and "ritangira" not in left
    assert "décret-loi sort ses effets" in left and "décret-loi" not in right


def test_older_french_articles_abbreviated_art_are_articles_and_a_reference_is_not():
    # The 1970s Gazette heads French articles "Art. 2." (rw-decree-law-20-76 counted 1 article in
    # French against 4 in Kinyarwanda); "Art. 3 de la loi …" opening a wrapped line is a reference.
    lines = _lines(
        ["Décret-loi n° 20/76 du 20 avril 1976 octroyant une prime.", "Nous, HABYARIMANA Juvénal,"],
        [
            "Art. 1er.",
            "Toute personne qui aura découvert un gisement bénéficiera d'une prime.",
            "Art. 2.",
            "L'importance d'un gisement est appréciée.",
            "Art. 3 de la loi du 27 avril 1971 reste applicable.",
            "Art. 3.",
            "Le présent décret-loi sort ses effets à la date de sa signature.",
        ],
    )
    nodes = RG.structure(lines, "fr")
    assert [n["article"] for n in nodes if n.get("article")] == ["1", "2", "3"]


def test_articles_abbreviated_in_capitals_are_articles():
    # Organic Law 1/1985 prints "ART. 2." over each article: read as paragraphs, 41 of its 42 articles were lost.
    lines = _lines(
        ["Loi organique n° 1/1985 du 29 janvier 1985 portant organisation de l'Education Nationale."],
        [
            "ARTICLE PREMIER.",
            "La présente loi organise l'Education Nationale.",
            "ART. 2.",
            "L'Education Nationale a pour but de contribuer à développer le sens moral.",
            "ART. 3.",
            "Elle comprend l'Education formelle.",
        ],
    )
    nodes = RG.structure(lines, "fr")
    assert [n["article"] for n in nodes if n.get("article")] == ["1", "2", "3"]


def test_a_repealed_article_amends_its_law_and_a_repealed_law_is_repealed():
    lines = [
        {"text": text}
        for text in [
            "Having reviewed Law n° 5/2001 of 01/02/2001 governing examples;",
            "Article One: Working hours",
            "Article 43 of the Law n° 066/2018 of 30/08/2018 regulating labour in Rwanda is amended as follows:",
            "“The working hours are determined by an Order.”",
            "Article 2: Weekly rest",
            "Article 44 of Law n° 66/2018 of 30/08/2018 regulating labour in Rwanda is repealed.",
            "Article 3: Repealing provision",
            "Law nº 028/2023 of 19/05/2023 on the prevention of money laundering, as amended by Law",
            "n° 9/2024 of 02/03/2024, and Presidential Order n° 046/01 of 29/05/2019 determining examples",
            "are hereby repealed. All prior legal provisions contrary to this Law are repealed.",
            "Article 4: Saving and repealing provisions",
            "Save Article 163 of Law n° 13/2009 of 27/05/2009 regulating labour in Rwanda, its other",
            "provisions as well as other prior legal provisions contrary to this Law are repealed.",
        ]
    ]
    entry = {
        "kind": "law",
        "number": "027/2026",
        "versions": {
            "en": {"title": "LAW N° 027/2026 OF 18/05/2026 AMENDING THE LAW N° 66/2018 OF 30/08/2018"}
        },
    }
    found = {(c["kind"], c["instrument"], c["number"], c["year"]): c for c in RG.cited({"en": lines}, entry)}
    assert set(found) == {
        ("amends", "law", "066/2018", "2018"),
        ("repeals", "law", "028/2023", "2023"),
        ("repeals", "presidential_order", "046/01", "2019"),
        ("repeals", "law", "13/2009", "2009"),
    }  # not the law it was made under, nor the one that only amended the law it repeals
    labour = found["amends", "law", "066/2018", "2018"]
    assert labour["target"] == "Law n° 066/2018 of 30/08/2018 regulating labour in Rwanda"
    assert labour["note"] == "Articles 43 and 44" and "words" not in labour  # repealing words only
    assert found["repeals", "law", "028/2023", "2023"]["target"] == (
        "Law nº 028/2023 of 19/05/2023 on the prevention of money laundering"
    )
    # Each law it repeals keeps the provision that does, with its heading, as printed.
    provision = (
        "Article 3: Repealing provision Law nº 028/2023 of 19/05/2023 on the prevention of money laundering, "
        "as amended by Law n° 9/2024 of 02/03/2024, and Presidential Order n° 046/01 of 29/05/2019 determining "
        "examples are hereby repealed."
    )
    assert found["repeals", "law", "028/2023", "2023"]["words"] == provision
    assert found["repeals", "presidential_order", "046/01", "2019"]["words"] == provision
    assert "note" not in found["repeals", "presidential_order", "046/01", "2019"]
    saved = found["repeals", "law", "13/2009", "2009"]  # all but one article
    assert (saved["target"], saved["note"]) == (
        "Law n° 13/2009 of 27/05/2009 regulating labour in Rwanda",
        "Except Article 163",
    )


def test_a_repealing_provision_is_kept_as_printed_with_the_page_it_begins_on():
    printed = [
        (106, "Article 104: Language provision"),
        (106, "This Law was drafted, considered and adopted in Ikinyarwanda."),
        (107, "Article 105: Repealing provision"),
        (107, "Law n° 026/2019 of 8/09/2019 on tax procedures and all"),
        (107, "prior legal provisions contrary to this Law are repealed."),
    ]
    entry = {"kind": "law", "number": "020/2023", "versions": {"en": {"title": "LAW N° 020/2023"}}}
    [link] = RG.cited({"en": [{"text": text, "page": page} for page, text in printed]}, entry)
    assert (link["kind"], link["page"]) == ("repeals", 107)
    assert link["words"] == (
        "Article 105: Repealing provision Law n° 026/2019 of 8/09/2019 on tax procedures and all prior legal "
        "provisions contrary to this Law are repealed."
    )
    # Named only in its title: the title as printed, on the instrument's first page.
    title = "LAW N° 1/2030 OF 01/01/2030 REPEALING LAW N° 5/2001 OF 01/02/2001"
    titled = {"kind": "law", "number": "1/2030", "versions": {"en": {"title": title, "pages": [4, 5]}}}
    [link] = RG.cited({"en": [{"text": "", "page": 4}]}, titled)
    assert (link["kind"], link["number"], link["words"], link["page"]) == ("repeals", "5/2001", title, 4)


def test_a_title_names_the_law_it_amends_and_a_french_text_is_read_where_there_is_no_english():
    entry = {
        "kind": "law",
        "number": "43/2018",
        "versions": {
            "fr": {
                "title": "LOI N° 43/2018 DU 13/08/2018 MODIFIANT LA LOI N° 19/2008 DU 14/07/2008 RELATIVE À L’HYMNE"
            }
        },
    }
    lines = [
        {
            "text": "Article 2 : L’article 7 ter de la Loi n° 19/2008 du 14/07/2008 relative à l’hymne est abrogé."
        }
    ]
    [link] = RG.cited({"fr": lines, "rw": [{"text": "Ingingo ya 2"}]}, entry)
    assert (link["kind"], link["number"], link["note"]) == ("amends", "19/2008", "Article 7 ter")
    assert link["target"] == "Loi n° 19/2008 du 14/07/2008 relative à l’hymne"
    [title] = RG.cited({"fr": [{"text": ""}]}, entry)  # only the title: the law it amends, itself left out
    assert (title["kind"], title["number"]) == ("amends", "19/2008")
    assert title["target"].startswith("Loi n° 19/2008 du 14/07/2008")


def test_a_bis_number_is_its_own_law_not_the_law_with_the_plain_number():
    def number(text, language="en"):
        return RG.openings([{"text": text, "page": 1}], language)[0]["number"]

    assert number("LAW N° 001 BIS /2021 OF 04/02/2021 APPROVING RATIFICATION") == "001bis/2021"
    assert number("LOI N° 001 bis/2021 DU 04/02/2021 APPROUVANT", "fr") == "001bis/2021"
    assert number("LAW N°53BIS/2013 OF 01/01/2013 GOVERNING EXAMPLES") == "53bis/2013"
    assert number("LAW N° 001/2021 OF 04/02/2021 GOVERNING EXAMPLES") == "001/2021"
    assert number("LAW N° 12 OF 2001 GOVERNING EXAMPLES") == "12"
    assert number("MINISTERIAL ORDER N° 001/19/10/TC OF 15/03/2019 X") == "001/19/10/TC"
    [link] = RG.cited(
        {"en": [{"text": "Law n° 001 bis /2021 of 04/02/2021 approving examples is repealed."}]},
        {"kind": "law", "number": "1/2022", "versions": {}},
    )
    assert (link["number"], RG.number_key(link["number"])) == ("001 bis /2021", "1-bis-2021")


def test_kinyarwanda_texts_and_preambles_give_what_a_text_repeals_amends_and_is_made_under():
    rw = [
        {"text": text}
        for text in [
            "Ashingiye ku Itegeko nº 20/2000 ryo kuwa 26 Nyakanga 2000 ryerekeye imiryango idaharanira",
            "inyungu, cyane cyane mu ngingo yaryo ya 8, iya 9 n’iya 10;",
            "Ishingiye ku masezerano yemejwe n’Iteka rya Perezida nº 47/01 ryo ku wa 14/04/2002;",
            "Ingingo ya 3: Ingingo ya 44 y’Itegeko n° 66/2018 ryo ku wa 30/08/2018 rigenga umurimo mu",
            "Rwanda ivanyweho.",
            "Ingingo ya 75: Ingingo ivanaho Itegeko nº 028/2023 ryo ku wa 19/05/2023 ryerekeye gukumira",
            "iyezandonke rivanyweho. Ingingo ya 76: Ingingo izigama",
        ]
    ]
    entry = {
        "kind": "ministerial_order",
        "number": "114/11",
        "versions": {"rw": {"title": "ITEKA RYA MINISITIRI"}},
    }
    found = {(c["kind"], c["instrument"], c["number"], c["year"]): c for c in RG.cited({"rw": rw}, entry)}
    assert set(found) == {
        ("made_under", "law", "20/2000", "2000"),  # not the order a treaty was ratified by
        ("amends", "law", "66/2018", "2018"),
        ("repeals", "law", "028/2023", "2023"),
    }
    assert found["made_under", "law", "20/2000", "2000"]["note"] == "Articles 8, 9 and 10"
    assert found["made_under", "law", "20/2000", "2000"]["target"] == (
        "Itegeko nº 20/2000 ryo kuwa 26 Nyakanga 2000 ryerekeye imiryango idaharanira inyungu"
    )
    assert found["amends", "law", "66/2018", "2018"]["note"] == "Article 44"


def test_an_order_is_made_under_the_laws_its_preamble_names_first_in_each_language():
    en = [{"text": "Pursuant to Law n° 70/2019 of 10/01/2020 governing metrology, especially in Articles 4 and 9;"},
          {"text": "Pursuant to the Presidential Order N°27/01 of 18/07/2004, determining certain orders,"},
          {"text": "especially in Article One; Reviewing Prime Minister’s Order nº 96/03 of 25/08/2011;"}]  # fmt: skip
    fr = [
        {
            "text": "Vu la Loi n° 10/2011 du 13/05/2011 déterminant les missions, spécialement en son article 12 ;"
        }
    ]
    entry = {"kind": "ministerial_order", "number": "002/MINICOM/23", "versions": {}}
    made = [(c["instrument"], c["number"], c.get("note")) for c in RG.cited({"en": en}, entry)]
    assert made == [("law", "70/2019", "Articles 4 and 9"), ("presidential_order", "27/01", "Article 1")]
    [french] = RG.cited({"fr": fr}, entry)
    assert (french["kind"], french["number"], french["note"]) == ("made_under", "10/2011", "Article 12")
    assert french["target"] == "Loi n° 10/2011 du 13/05/2011 déterminant les missions"


def test_a_law_named_in_the_title_of_a_repealed_order_is_not_itself_repealed():
    lines = [{"text": "Article 60: Repealing provision Ministerial Order nº 005/12/10/TC of 22/06/2012 determining the"},
             {"text": "modalities for the implementation of Law nº 59/2011 of 31/12/2011 establishing revenue and all"},
             {"text": "prior provisions contrary to this Order are repealed."}]  # fmt: skip
    entry = {"kind": "ministerial_order", "number": "008/19/10/TC", "versions": {}}
    [link] = RG.cited({"en": lines}, entry)
    assert (link["kind"], link["instrument"], link["number"]) == (
        "repeals",
        "ministerial_order",
        "005/12/10/TC",
    )


def test_each_page_is_split_on_its_own_columns_not_an_earlier_pages():
    # Pipelines 2026-10-18.1 to .3 laid an earlier page's columns over a page whose own sat elsewhere
    # when the earlier gutters seemed to hold: lines were cut across languages, 3,588 orders lost.
    def three(spans):
        """A landscape page of the three languages, in columns at these places."""
        words = []
        for (x0, _), lines in zip(spans, (RW * 3, EN * 3, FR * 3), strict=True):
            y = 70.0
            for line in lines:
                x = x0
                for word in line.split():
                    words.append(
                        {"xmin": x, "ymin": y, "xmax": x + 5.0 * len(word), "ymax": y + 10, "text": word}
                    )
                    x += 5.0 * len(word) + 4
                y += 14
        return {"width": 842.0, "height": 595.0, "words": words}

    first = three([(70, 290), (300, 520), (530, 770)])
    second = three([(40, 250), (320, 520), (590, 800)])  # its own three columns, elsewhere
    pages = RG.split_issue([first, second])
    assert [(c["x0"], c["x1"]) for c in pages[1]["columns"]] != [
        (c["x0"], c["x1"]) for c in pages[0]["columns"]
    ]
    assert len(pages[1]["columns"]) == 3


def test_a_page_whose_measure_leaves_a_column_empty_takes_the_page_befores_languages_side_by_side(
    monkeypatch,
):
    # rw-decree-law-20-76, page 2: the signature centred across the gutter moved the measured gutter to
    # the margin, leaving the Kinyarwanda column empty and the Kinyarwanda in the French.
    fr = ["Le présent décret-loi sort ses effets", "à la date de sa signature et de la loi"]
    rw = ["Iri tegeko-teka ritangira gukurikizwa", "ku munsi ryashyiriweho umukono na ya"]
    first = _two_columns(
        ["Décret-loi n° 20/76 du 20 avril 1976", *fr * 8], ["Itegeko-teka nº 20/76", *rw * 8]
    )
    second = _two_columns(fr * 2, rw * 2, centred=["Kigali, le 20 avril 1976.", "HABYARIMANA J."])
    measured = RG.gazette_layout.columns
    margin = [(38.0, 560.0), (565.0, 595.0)]  # the measure's gutter at the margin: one column nearly empty
    monkeypatch.setattr(
        RG.gazette_layout,
        "columns",
        lambda page: margin if page["words"] == second["words"] else measured(page),
    )
    pages = RG.split_issue([first, second])
    assert [c["language"] for c in pages[1]["columns"]] == ["fr", "rw"]
    left, right = (" ".join(line["text"] for line in c["lines"]) for c in pages[1]["columns"])
    assert "ritangira gukurikizwa" in right and "ritangira" not in left
    # After a page of one column, or of a table's columns, nothing is taken: the page keeps its own.
    table = _two_columns(["Administrative Unit"] * 12, ["Job Title Director of Unit"] * 12)
    lone = RG.split_issue([table, second])[1]
    assert [(c["x0"], c["x1"]) for c in lone["columns"]] == margin


# --- born-digital pages checked against Google's OCR (check_text_layer) -----------------------------


def test_a_born_digital_line_is_checked_against_the_ocr_words_inside_its_box():
    def line(text, row, page=1, **extra):
        return {
            "text": text,
            "page": page,
            "x0": 100,
            "y0": 100 + 40 * row,
            "x1": 400,
            "y1": 120 + 40 * row,
            **extra,
        }

    def ocr(text, row, confidence=0.98):
        x = 0.1
        out = []
        for word in text.split():
            out.append(
                {
                    "text": word,
                    "x0": x,
                    "y0": 0.1 + 0.04 * row + 0.003,
                    "x1": x + 0.02,
                    "y1": 0.117 + 0.04 * row,
                    "confidence": confidence,
                }
            )
            x += 0.025
        return out

    lines = [
        line("Article 4 : Le décret est publié.", 0),  # agrees
        line("Article 5 du décret n° 12", 1),  # the page prints 3: a number differs
        line("fevrier 1950 est remplace", 2),  # the page prints the accents the layer lacks
        line("Iteka rya Minisitiri nº 93/03", 3),  # º and ° are one sign
        line("NOMINATION DU DIRECTEUR", 4),  # the OCR's Greek look-alikes are not a difference
        line("Ingingo ya 3 n’amategeko", 6),  # the apostrophe the OCR reads as a letter is the same sign
        line("est du est", 7),  # the same words in another order are no difference
        line("Itegeko Ngenga N o 31/2008 nk’uko", 8),  # "Nº" with its raised o apart; another apostrophe
        line("2 o Ms. UWITONZE", 9),  # an ordinal's raised o apart
        line("valables et bulletins nuls", 10),  # an unclear image: the OCR is no check here
        line("Taux 12 % 15 %", 5, table=True),  # a table's cells: its page is reviewed whole
        line("Article 9 : Abrogation", 0, page=2),  # a page the OCR did not check
    ]
    words = (
        ocr("Article 4 : Le décret est publié.", 0)
        + ocr("Article 3 du décret n° 12", 1)
        + ocr("février 1950 est remplacé", 2)
        + ocr("Iteka rya Minisitiri n° 93/03", 3)
        + ocr("ΝΟΜΙΝΑTION DU DIRECTEUR", 4)
        + ocr("Taux 21 % 15 %", 5)
        + ocr("Ingingo ya 3 nʼamategeko", 6)
        + ocr("du est est", 7)
        + ocr("Itegeko Ngenga N°31/2008 nkʻuko", 8)
        + ocr("2° Ms. UWITONZE", 9)
        + ocr("valavis tulles nuis", 10, confidence=0.34)
    )
    node = {"kind": "paragraph", "page": 1, "lines": lines}
    checked = RG.check_text_layer([node], {1: {"words": words}}, {1: (1000.0, 1000.0), 2: (1000.0, 1000.0)})
    assert checked == {1}
    flags = {f["kind"]: f for f in node["flags"]}
    assert set(flags) == {"text_layer_differs", "accents_missing", "check_unclear"}
    assert (flags["check_unclear"]["severity"], flags["check_unclear"]["primary"]) == (
        "low",
        "valables et bulletins nuls",
    )
    assert (flags["text_layer_differs"]["severity"], flags["text_layer_differs"]["primary"]) == (
        "medium",
        "5",
    )
    assert flags["text_layer_differs"]["others"] == {"Google OCR": "3"}
    assert flags["accents_missing"]["severity"] == "low"
    assert flags["accents_missing"]["others"] == {"Google OCR": "février remplacé"}


def test_a_page_whose_text_layer_the_ocr_checked_counts_as_compared_for_routing():
    from workbench import routing

    reading = {
        "checks": {"text_checked_by_ocr": [3]},
        "pages": [{"page": 2, "checks": {}}, {"page": 3, "checks": {}}],
    }
    assert routing.compared(reading) == {3}


def test_a_long_title_is_read_whole_over_a_page_break_but_stops_at_a_heading_or_the_contents():
    """A ratification law's title runs a dozen narrow-column lines; it was cut at eight. Its date is
    still the first printed in its opening lines, never the ratified agreement's."""
    lines = [
        "LAW N° 001/2026 OF 19/01/2026",
        "APPROVING THE RATIFICATION OF",
        "THE GRANT AGREEMENT BETWEEN",
        "THE REPUBLIC OF RWANDA AND",
        "THE INTERNATIONAL BANK FOR",
        "RECONSTRUCTION AND",
        "DEVELOPMENT ACTING AS AN",
        "IMPLEMENTING AGENCY OF THE",
        "GLOBAL FUND SIGNED IN KIGALI",
        "ON 12/11/2025",
        "TABLE OF CONTENTS",
    ]
    found = RG.openings([{"text": t, "page": 1} for t in lines], "en")[0]
    assert found["title"].endswith("SIGNED IN KIGALI ON 12/11/2025") and found["date"] == "2026-01-19"
    chapter = RG.openings(
        [{"text": t, "page": 1} for t in [*lines[:3], "CHAPTER ONE: GENERAL PROVISIONS"]], "en"
    )[0]
    assert (
        chapter["title"]
        == "LAW N° 001/2026 OF 19/01/2026 APPROVING THE RATIFICATION OF THE GRANT AGREEMENT BETWEEN"
    )
    # Begun at the foot of a page, it goes on over the next page's running head, however spelt.
    paged = [{"text": t, "page": 1} for t in lines[:4]]
    paged += [{"text": "Oficcial Gazette nº 53 of 31/12/2012", "page": 2}]
    paged += [{"text": t, "page": 2} for t in lines[4:]]
    crossed = RG.openings(paged, "en")[0]
    assert crossed["title"].endswith("SIGNED IN KIGALI ON 12/11/2025") and "Gazette" not in crossed["title"]
    assert crossed["date"] == "2026-01-19"
    contents = RG.openings([{"text": t, "page": 1} for t in [*lines[:3], "IBIRIMO"]], "en")[0]
    assert contents["title"].endswith("GRANT AGREEMENT BETWEEN")
    assert RG.shortened("UMUGEREKA W'ITEGEKO RYEMERA KWEMEZA", 20) == "UMUGEREKA W'ITEGEKO…"
    assert RG.shortened("Short", 20) == "Short"


def _stream(language, texts, page=1):
    return [{"text": t, "page": page} for t in texts]


def test_a_heading_split_over_two_lines_is_recognised_in_every_language():
    """Kinyarwanda and French print the kind on one line and the number on the next ("ITEKA RYA
    MINISITIRI W'INTEBE" / "N°003/03 RYO KU WA 16/01/2015 …"); before 2026-10-29 only the English, on
    one line, was found."""
    rw = RG.openings(
        _stream(
            "rw",
            ["ITEKA RYA MINISITIRI W’INTEBE", "N°003/03 RYO KU WA 16/01/2015 RIGENA", "UBURYO AMAHUGURWA"],
        ),
        "rw",
    )
    fr = RG.openings(
        _stream("fr", ["ARRETE DU PREMIER MINISTRE", "N°003/03 DU 16/01/2015 PORTANT", "MODALITES"]), "fr"
    )
    assert [(o["kind"], o["number"], o["date"]) for o in rw] == [
        ("prime_ministers_order", "003/03", "2015-01-16")
    ]
    assert [(o["kind"], o["number"]) for o in fr] == [("prime_ministers_order", "003/03")]
    bnr = RG.openings(_stream("rw", ["AMABWIRIZA RUSANGE N° 67/2023 YO", "KU WA 14/06/2023 YEREKEYE"]), "rw")
    assert [(o["kind"], o["number"]) for o in bnr] == [("regulations", "67/2023")]
    pm = RG.openings(
        _stream("rw", ["AMABWIRIZA YA MINISITIRI W’INTEBE", "N°003/03 YO KUWA 03/12/2013 AGENGA"]), "rw"
    )
    assert [(o["kind"], o["number"]) for o in pm] == [("instructions", "003/03")]
    constitution = RG.openings(
        _stream("en", ["THE CONSTITUTION OF THE", "REPUBLIC OF RWANDA OF 2003", "REVISED IN 2015"]), "en"
    )
    assert [o["kind"] for o in constitution] == ["constitution"]


def test_orders_with_one_title_and_date_are_kept_apart_by_their_bodies():
    """Each short order prints its title over its contents and again over its body; the body, known by
    its enacting words or its signature's date, keeps one order from being merged into the next
    (Gazette n° 14 of 04/04/2016 gave 9 of its 22 orders before 2026-10-29)."""
    lines = []
    for number in ("34/03", "35/03", "36/03"):
        title = [f"PRIME MINISTER’S ORDER N°{number} OF", "22/03/2016 APPOINTING A DIRECTOR"]
        lines += title + ["TABLE OF CONTENTS", "Article One : Appointment"]
        lines += title + [
            "The Prime Minister,",
            "HEREBY ORDERS:",
            "Article One: Appointment",
            "Kigali, on 22/03/2016",
        ]
    found = RG.instruments({"rw": [], "en": _stream("en", lines), "fr": []})
    assert [entry["number"] for entry in found] == ["34/03", "35/03", "36/03"]


def test_notices_are_recorded_as_notices_and_an_issue_of_notices_by_its_name():
    lines = _stream(
        "rw",
        [
            "ITEKA RYA PEREZIDA N° 1/01 RYO KU WA 01/01/2020",
            "Twebwe, KAGAME Paul,",
            "ICYEMEZO CYO GUHINDURA AMAZINA",
            "Uwitwa X",
            "Uwitwa Y",
        ],
    )
    found = RG.instruments({"rw": lines[:2], "en": [], "fr": []})
    found[0]["versions"]["rw"]["end"] = 2
    notices = RG.notices({"rw": lines, "en": [], "fr": []}, found)
    assert [(n["kind"], n["start"], n["end"]) for n in notices] == [("name_change", 2, 5)]
    journal = RG.notices(
        {"rw": _stream("rw", ["Umwaka wa 65", "Company X Ltd"]), "en": [], "fr": []},
        [],
        "Igazeti ya Leta n° 01_Amazina + RDB Journal",
    )
    assert [(n["kind"], n["start"], n["end"]) for n in journal] == [("name_change", 0, 2)]


def test_a_language_without_a_recognised_heading_is_found_by_the_pages_it_shares():
    """The languages are printed side by side: an English text whose heading was not recognised is the
    instrument whose other languages share its pages, marked found by its pages (2026-10-29)."""
    body = [f"Article {k}: words of the order printed here in English for the reader" for k in range(1, 6)]
    streams = {
        "rw": _stream(
            "rw", ["ITEKA RYA PEREZIDA N° 1/01 RYO KU WA 01/01/2020", "Twebwe, KAGAME Paul,"], page=2
        ),
        "en": _stream("en", ["PRESIDENTIAL ORDR No1/01 OF 01/01/2020", *body], page=2),
        "fr": [],
    }
    found = RG.instruments(streams)
    assert list(found[0]["versions"]) == ["rw"]
    RG.fill_by_page(streams, found)
    english = found[0]["versions"]["en"]
    assert english["by_page"] and (english["start"], english["end"]) == (0, 6)


def test_one_instrument_known_by_number_in_one_language_and_by_date_in_another_is_one():
    streams = {
        "rw": _stream("rw", ["ITEKA RYA PEREZIDA N° 1/01 RYO KU WA 01/01/2020"], page=2),
        "en": [],
        "fr": _stream("fr", ["ARRÊTÉ PRÉSIDENTIEL DU 01/01/2020"], page=2),
    }
    found = RG.instruments(streams)
    assert len(found) == 1 and set(found[0]["versions"]) == {"rw", "fr"} and found[0]["number"] == "1/01"


def _word(text, x0, x1, y):
    return {"text": text, "xmin": x0, "xmax": x1, "ymin": y, "ymax": y + 8}


def test_a_cover_whose_title_lines_span_the_page_is_read_by_the_next_pages_columns():
    """An RLRC cover: three title lines across the page (Kinyarwanda, English, French), then the three
    languages side by side. Before 2026-10-29 the page had no gutter, no language, and reached no
    document; now each line goes to its language, the title lines by their order."""
    words = [
        _word("AMASEZERANO", 10, 80, 10),
        _word("MPUZAMAHANGA", 85, 160, 10),
        _word("IMITI", 165, 200, 10),
        _word("TREATY", 10, 60, 30),
        _word("OF THE", 65, 120, 30),
        _word("AGENCY", 125, 190, 30),
        _word("TRAITÉ", 10, 60, 50),
        _word("PORTANT", 65, 120, 50),
        _word("CRÉATION", 125, 200, 50),
        _word("Yemerejwe", 10, 80, 80),
        _word("Adopted", 110, 180, 80),
        _word("Adoptée", 210, 280, 80),
    ]
    split = {
        "page": 1,
        "width": 300,
        "height": 400,
        "layout": "single",
        "columns": [{"language": None, "x0": 0, "x1": 290, "lines": []}],
        "furniture": [],
    }
    page = RG.cover_page({"words": words}, split, [(0, 90), (100, 190), (200, 290)])
    texts = {c["language"]: [line["text"] for line in c["lines"]] for c in page["columns"]}
    assert page["layout"] == "cover"
    assert texts["rw"] == ["AMASEZERANO MPUZAMAHANGA IMITI", "Yemerejwe"]
    assert texts["en"] == ["TREATY OF THE AGENCY", "Adopted"]
    assert texts["fr"] == ["TRAITÉ PORTANT CRÉATION", "Adoptée"]
    assert all(line["cover"] for c in page["columns"] for line in c["lines"])


def test_an_order_is_signed_not_promulgated_and_its_signatories_and_cabinet_are_read():
    """A Prime Minister's order: the Prime Minister signs under the date, a minister countersigns, the
    Minister of Justice seals; the Cabinet's approval is printed in the preamble (2026-10-29: an order's
    date was filed as a law's promulgation, and who signed it was never read)."""
    lines = [
        "PRIME MINISTER’S ORDER N°34/03 OF 22/03/2016 APPOINTING A DIRECTOR",
        "The Prime Minister,",
        "After consideration and approval by the Cabinet, in its session of 09/09/2015;",
        "HEREBY ORDERS:",
        "Article One: Appointment",
        "Kigali, on 22/03/2016",
        "(sé)",
        "MUREKEZI Anastase",
        "Prime Minister",
        "(sé)",
        "UWIZEYE Judith",
        "Minister of Public Service and Labour",
        "Seen and sealed with the Seal of the",
        "Republic:",
        "(sé)",
        "BUSINGYE Johnston",
        "Minister of Justice/Attorney General",
    ]
    stream = [
        {"text": t, "page": 6, "x0": 0, "x1": 200, "y0": 12 * k, "y1": 12 * k + 10}
        for k, t in enumerate(lines)
    ]
    entry = {
        "kind": "prime_ministers_order",
        "number": "34/03",
        "date": "2016-03-22",
        "versions": {"en": {"title": lines[0], "pages": [6, 8]}},
    }
    values, _, inferred, evidence = RG.suggest({"en": stream}, entry, {"date": "2016-04-04"})
    assert values["step:signed.date"] == "2016-03-22" and "step:promulgated.date" not in values
    assert values["step:approved:cabinet.date"] == "2015-09-09"
    assert (
        values["profile.signed_by"] == "MUREKEZI Anastase" and values["profile.authority"] == "Prime Minister"
    )
    assert values["profile.countersigned_by"] == ["UWIZEYE Judith, Minister of Public Service and Labour"]
    assert values["step:sealed.person"] == "BUSINGYE Johnston, Minister of Justice/Attorney General"
    assert evidence["step:approved:cabinet.date"]["evidence"].startswith("approval by the Cabinet")
    assert inferred["step:sealed.date"]["value"] == "2016-03-22"  # inferred, not filled in


def test_an_rlrc_covers_facts_are_suggested_with_their_words():
    cover = [
        "TREATY OF THE AFRICAN MEDICINES AGENCY (AMA)",
        "Translated into Kinyarwanda from French and English",
        "Adopted in Addis Ababa, on 12 th June 2019",
        "Ratified by the Presidential Order n° 119/01 of 6 th November 2019 ; Official",
        "Gazette of the Republic of Rwanda n° special of 13 th November 2019",
    ]
    stream = [
        {
            "text": t,
            "page": 1,
            "cover": True,
            "across": k == 0,
            "x0": 0,
            "x1": 200,
            "y0": 12 * k,
            "y1": 12 * k + 10,
        }
        for k, t in enumerate(cover)
    ] + [{"text": "PREAMBLE", "page": 2, "x0": 0, "x1": 200, "y0": 0, "y1": 10}]
    entry = {
        "kind": "agreement",
        "number": "473bb8c4b5a5",
        "number_made": True,
        "date": None,
        "title_from_listing": True,
        "versions": {
            lang: {"title": "African medicine agency fn2", "pages": [1, 54]} for lang in ("rw", "en", "fr")
        },
    }
    values, legal, _, evidence = RG.suggest({"en": stream, "rw": [], "fr": []}, entry, {})
    # A treaty in English is cited in title case (2026-11-16); its full title as printed.
    assert values["identity.title"] == "Treaty of the African Medicines Agency (AMA)"
    assert values["identity.full_title"] == "TREATY OF THE AFRICAN MEDICINES AGENCY (AMA)"
    assert "identity.number.value" not in values  # the fingerprint names nothing printed
    assert values["profile.adopted_at"] == "Addis Ababa" and values["event:adopted.date"] == "2019-06-12"
    assert values["profile.parties"] == [{"party": "Rwanda", "ratified": "2019-11-06"}]
    assert values["publication.number"] == "Special" and values["publication.date"] == "2019-11-13"
    assert values["identity.year"] == "2019"
    assert legal["expressions"]["authority"]["rw"]["value"] == "official_translation"
    assert legal["expressions"]["authority"]["en"]["value"] == "authoritative"
    assert evidence["event:adopted.date"]["page"] == 1


def test_a_cover_is_read_in_its_blocks_and_the_title_printed_again_after_it_is_the_heading():
    """2026-10-30: an RLRC cover was read as one heading running on through the translation, adoption
    and ratification lines; the title printed again on the next page was then read as the body."""

    def line(text, page, y, **more):
        return {"text": text, "page": page, "x0": 0, "x1": 200, "y0": y, "y1": y + 10, **more}

    stream = [
        line("CONVENTION ESTABLISHING THE COMMUNITY", 1, 0, cover=True, across=True),
        line("CONVENTION ESTABLISHING", 1, 40, cover=True),
        line("THE COMMUNITY", 1, 52, cover=True),
        line("Translated into Kinyarwanda from", 1, 90, cover=True),
        line("French and English", 1, 102, cover=True),
        line("Adopted in Gisenyi, on 20 September 1976", 1, 140, cover=True),
        line("CONVENTION ESTABLISHING THE COMMUNITY", 2, 0),
        line("PREAMBLE", 2, 30),
    ]
    nodes = RG.structure(stream, "en")
    assert [(n["kind"], n["text"]) for n in nodes] == [
        ("heading", "CONVENTION ESTABLISHING THE COMMUNITY"),
        ("paragraph", "CONVENTION ESTABLISHING THE COMMUNITY"),
        ("paragraph", "Translated into Kinyarwanda from French and English"),
        ("paragraph", "Adopted in Gisenyi, on 20 September 1976"),
        ("heading", "CONVENTION ESTABLISHING THE COMMUNITY"),
        ("paragraph", "PREAMBLE"),
    ]
    assert [n["page"] for n in nodes] == [1, 1, 1, 1, 2, 2]


def test_the_date_above_the_signatures_is_read_in_each_language_and_as_typeset():
    """2026-10-30: only "Kigali, on …" was read, and 1,032 works had no signature date."""
    for printed, date in (
        ("Kigali, on 22/01/2007", ("22", "01", "2007")),
        ("Kigali, le 13/04/2018", ("13", "04", "2018")),
        ("Kigali, kuwa 26/04/2007", ("26", "04", "2007")),
        ("Kigali ku wa 27/02/2015", ("27", "02", "2015")),
        ("Kigali on 30/03/2009", ("30", "03", "2009")),
        ("Kigali, on27/7/2015", ("27", "7", "2015")),
    ):
        assert RG.KIGALI.search(printed).groups() == date, printed
    assert RG.KIGALI.search("the Agreement signed in Kigali on 12/05/2010 is ratified") is None


def _order(lines, language="en"):
    stream = [
        {"text": t, "page": 6, "x0": 0, "x1": 200, "y0": 30 * k, "y1": 30 * k + 10}
        for k, t in enumerate(lines)
    ]
    entry = {
        "kind": "ministerial_order",
        "number": "05/2018",
        "date": "2018-04-13",
        "versions": {language: {"title": lines[0], "pages": [6, 8]}},
    }
    return RG.suggest({language: stream}, entry, {"date": "2018-05-02"})


def test_when_a_text_commences_is_suggested_in_french_and_kinyarwanda_and_on_its_signature():
    """2026-10-30: only "comes into force on the date of its publication", in English, was read."""
    french = [
        "ARRETE MINISTERIEL N°05/2018 DU 13/04/2018",
        "PREAMBULE",
        "Article 3 : Entrée en vigueur",
        "Le présent arrêté entre en vigueur le jour de sa publication au Journal Officiel.",
        "Kigali, le 13/04/2018",
    ]
    _, legal, _, _ = _order(french, "fr")
    assert legal["step:commenced.date"]["value"] == "2018-05-02"
    assert legal["step:commenced.date"]["evidence"].startswith("Le présent arrêté entre en vigueur")
    kinyarwanda = [
        "ITEKA RYA MINISITIRI N°05/2018 RYO KU WA 13/04/2018",
        "IRANGASHINGIRO",
        "Ingingo ya 3: Igihe iteka ritangira gukurikizwa",
        "Iri teka ritangira gukurikizwa umunsi ryatangarijweho mu Igazeti ya Leta.",
        "Kigali, kuwa 13/04/2018",
    ]
    values, legal, _, _ = _order(kinyarwanda, "rw")
    assert values["step:signed.date"] == "2018-04-13"
    assert legal["step:commenced.date"]["value"] == "2018-05-02"
    signature = [
        "MINISTERIAL ORDER N°05/2018 OF 13/04/2018",
        "PREAMBLE",
        "Article 3: Commencement",
        "This Order shall come into force on the date of its signature.",
        "Kigali, on 13/04/2018",
    ]
    _, legal, _, _ = _order(signature)
    assert legal["step:commenced.date"]["value"] == "2018-04-13"
    assert "signature" in legal["step:commenced.date"]["evidence"]


def test_the_cabinets_approval_is_read_in_each_language_and_spelled_out():
    """2026-10-30: only "approval by the Cabinet, in its session of dd/mm/yyyy", in English, was read."""
    for printed, date in (
        ("After consideration and approval by the Cabinet, in its session of 09/09/2015;", "2015-09-09"),
        (
            "After consideration and approval by Cabinet, meeting in its session of 12 November 2003;",
            "2003-11-12",
        ),
        ("Après examen et adoption par le Conseil des Ministres, en sa séance du 14/09/2018 ;", "2018-09-14"),
        (
            "Après examen et adoption par le Conseil des Ministres en sa séance du 26 Janvier 2005;",
            "2005-01-26",
        ),
        ("Amaze kubona icyemezo cy‟Inama y‟Abaminisitiri yo kuwa 20 Werurwe 2002;", "2002-03-20"),
    ):
        assert RG.cabinet_date(RG.CABINET.search(printed)) == date, printed


def test_a_text_titled_from_its_files_name_takes_its_printed_title():
    """2026-10-30: 608 RLRC texts whose heading was not recognised kept their file's name as their title.
    Their first heading's title is read past a masthead, a logo's words and the other languages'."""
    for language, heading, title in (
        (
            "fr",
            "N° 16 15 REPUBLIQUE RWANDAISE A. — LOIS. A. — AMATEGEKO. LOI N° 35/90 DU 22 JUIN 1990 PORTANT "
            "ORGANISATION ADMINISTRATIVE DE LA VILLE DE KIGALI Nous, HABYARIMANA",
            "LOI N° 35/90 DU 22 JUIN 1990 PORTANT ORGANISATION ADMINISTRATIVE DE LA VILLE DE KIGALI",
        ),
        (
            "en",
            "Kingdom of the Netherlands AIR SERVICES AGREEMENT BETWEEN THE REPUBLIC OF RWANDA AND THE KINGDOM "
            "OF THE NETHERLANDS Alb",
            "AIR SERVICES AGREEMENT BETWEEN THE REPUBLIC OF RWANDA AND THE KINGDOM OF THE NETHERLANDS",
        ),
        (
            "en",
            "AMASEZERANO MPUZAMAHANGA YEREKEYE IMITI CONVENTION ON PSYCHOTROPIC SUBSTANCES CONVENTION SUR LES",
            "CONVENTION ON PSYCHOTROPIC SUBSTANCES",
        ),
        (
            "fr",
            "397 — GOUVERNEMENT GENERAL. Ordonnance n° 22/196 du 28 juin 1956. Ordonnantie nr. 22/196 van 28",
            "Ordonnance n° 22/196 du 28 juin 1956",
        ),
    ):
        assert RG.title_from_heading(heading, language) == title


def test_who_issues_an_order_is_read_from_its_opening_in_each_language():
    """2026-10-30: read only from the signatures, which 2,572 works' readers did not find."""
    for language, opening, office in (
        ("en", "The Minister of Health,", "Minister of Health"),
        ("en", "We, KAGAME Paul, President of the Republic;", "President of the Republic"),
        ("fr", "Le Premier Ministre,", "Premier Ministre"),
        ("fr", "Nous, HABYARIMANA Juvénal, Président de la République,", "Président de la République"),
        ("rw", "Minisitiri w’Ubuzima,", "Minisitiri w’Ubuzima"),
        ("fr", "Le Gouverneur Général,", "Gouverneur Général"),
    ):
        lines = ["ORDER N° 1/2010", "PREAMBLE", opening, "HEREBY ORDERS:", "Article One"]
        stream = [
            {"text": t, "page": 3, "x0": 0, "x1": 200, "y0": 30 * k, "y1": 30 * k + 10}
            for k, t in enumerate(lines)
        ]
        found = RG.issuer({language: stream})
        assert found and found["value"] == office and found["page"] == 3, opening


def test_signatures_are_read_in_french_and_kinyarwanda():
    """2026-10-30: only English offices were known, so 1,084 French and Kinyarwanda texts had no signers."""

    def lines(texts):
        return [{"text": t, "page": 9} for t in texts]

    french = ["Kigali, le 25/03/2010", "(sé)", "MAKUZA Bernard", "Premier Ministre", "(sé)", "KARUGARAMA Tharcisse",
              "Ministre de la Justice/Garde des Sceaux"]  # fmt: skip
    assert [(p["name"], p["role"]) for p in RG.signers(lines(french))] == [
        ("MAKUZA Bernard", "Premier Ministre"),
        ("KARUGARAMA Tharcisse", "Ministre de la Justice/Garde des Sceaux"),
    ]
    kinyarwanda = ["Kigali, kuwa 26/04/2007", "(sé)", "MUREKEZI Anastase", "Minisitiri w’Intebe",
                   "Bibonywe kandi bishyirwaho Ikirango cya Repubulika:", "(sé)", "BUSINGYE Johnston",
                   "Minisitiri w’Ubutabera/Intumwa Nkuru ya Leta"]  # fmt: skip
    assert [p["role"] for p in RG.signers(lines(kinyarwanda))] == [
        "Minisitiri w’Intebe",
        "Minisitiri w’Ubutabera/Intumwa Nkuru ya Leta",
    ]
    law = ["Kigali, le 13/04/2018", "Le Président de la République", "(sé)", "KAGAME Paul"]
    assert RG.signatories(law) == {"promulgated": "KAGAME Paul, Président de la République"}


def test_a_heading_without_a_date_takes_the_year_its_title_prints():
    """2026-10-30: 978 works had no year where their heading printed no date of its own."""
    lines = ["REGULATION N° 13/2011 ON DISCOUNT HOUSE ACTIVITIES", "PREAMBLE", "Article One: Purpose"]
    stream = [
        {"text": t, "page": 2, "x0": 0, "x1": 200, "y0": 30 * k, "y1": 30 * k + 10}
        for k, t in enumerate(lines)
    ]
    entry = {"kind": "regulations", "number": "13/2011", "date": None,
             "versions": {"en": {"title": lines[0], "pages": [2, 4]}}}  # fmt: skip
    values, _, _, evidence = RG.suggest({"en": stream}, entry, {})
    assert values["identity.year"] == "2011" and evidence["identity.year"]["page"] == 2


def test_a_signature_block_printed_once_for_every_language_goes_to_each_version_with_its_offices():
    """2026-10-31: Law 041/2024's signatures, printed once on its last page, went to the French version
    only, the English and Kinyarwanda texts ending before them (a quarter of a 60-work sample)."""

    def line(text, page=7, k=0):
        return {"text": text, "page": page, "x0": 300, "x1": 500, "y0": 20 * k, "y1": 20 * k + 10}

    printed = ["Kigali, 19/04/2024", "(sé)", "KAGAME Paul", "Perezida wa Repubulika", "President of the Republic",
               "Président de la République", "Bibonywe kandi bishyizweho Ikirango cya Repubulika:",
               "Seen and sealed with the Seal of the Republic:", "Vu et scellé du Sceau de la République:", "(sé)",
               "Dr UGIRASHEBUJA Emmanuel", "Ministre de la Justice et Garde des Sceaux"]  # fmt: skip
    french = [line("Article 3: Entrée en vigueur", 6), *(line(t, 7, k) for k, t in enumerate(printed))]
    assert RG.shared_signatures(french) == (1, 13)
    block = french[1:]
    assert [x["text"] for x in RG.own_signatures(block, "en")] == [
        "Kigali, 19/04/2024", "(sé)", "KAGAME Paul", "President of the Republic",
        "Seen and sealed with the Seal of the Republic:", "(sé)", "Dr UGIRASHEBUJA Emmanuel",
    ]  # fmt: skip
    assert "Président de la République" in [x["text"] for x in RG.own_signatures(block, "fr")]
    # The block ends with the signatures: an agreement printed after them is not copied with them.
    ratified = [
        *french,
        line("ACCORD ENTRE LA REPUBLIQUE DU RWANDA ET LE MALAWI", 8),
        line("Les Parties,", 8, 1),
    ]
    assert RG.shared_signatures(ratified) == (1, 13)
    # A version's own block, in its own language only, is not shared.
    own = [
        line("Kigali, le 19/04/2024"),
        line("(sé)", k=1),
        line("KAGAME Paul", k=2),
        line("Président de la République", k=3),
    ]
    assert RG.shared_signatures(own) is None
    # Each line of a signature block is its own paragraph, never a name run into its office.
    nodes = RG.structure(
        [
            line("PREAMBLE", 6),
            line("Article 3: Entry into force", 6, 1),
            *(line(t, 7, k) for k, t in enumerate(printed[:5])),
        ],
        "en",
    )
    assert [n["text"] for n in nodes[-5:]] == printed[:5]


def test_a_shared_signature_block_goes_only_to_versions_it_follows():
    """2026-10-31: where a French text ran on over the next instruments, a block far past the English
    and Kinyarwanda versions' ends was lent to them, which then ran on 100 pages and more."""

    def line(text, page, k=0):
        return {"text": text, "page": page, "x0": 300, "x1": 500, "y0": 20 * k, "y1": 20 * k + 10}

    block = [
        "Kigali, 19/04/2024",
        "(sé)",
        "KAGAME Paul",
        "President of the Republic",
        "Président de la République",
    ]
    english = [line("This Law comes into force on the date of its publication.", 6)]
    for page, takes in ((7, True), (40, False)):
        lines = {
            "fr": [line("Article 3: Entrée en vigueur", 6), *(line(t, page, k) for k, t in enumerate(block))],
            "en": list(english),
        }
        spans = {"fr": [2, page], "en": [2, 6]}
        RG.lend_signatures(lines, spans)
        assert (spans["en"] == [2, page]) is takes and (len(lines["en"]) > 1) is takes
        assert "President of the Republic" not in [x["text"] for x in lines["fr"]]  # each its own offices


def test_a_version_signed_in_its_own_column_keeps_its_signatures_when_the_date_is_printed_once():
    """2026-10-31: Prime Minister's Order 77/03 of 2017 prints one line of three dates over three
    columns of signatures; the English version, without a date line, took a garbled second copy."""

    def line(text, page=17, k=0):
        return {"text": text, "page": page, "x0": 300, "x1": 500, "y0": 20 * k, "y1": 20 * k + 10}

    lines = {
        "rw": [line("Kigali, ku wa 08/06/2017 Kigali, on 08/06/2017 Kigali, le 08/06/2017", 16),
               line("(sé)"), line("MUREKEZI Anastase", k=1), line("Minisitiri w’Intebe", k=2)],
        "en": [line("(sé)"), line("MUREKEZI Anastase", k=1), line("Prime Minister", k=2)],
    }  # fmt: skip
    before = {lang: list(v) for lang, v in lines.items()}
    RG.lend_signatures(lines, {"rw": [14, 17], "en": [14, 17]})
    assert lines == before  # no block is shared: each language signs in its own column


def test_a_version_that_ran_on_over_the_next_instrument_ends_where_it_begins_in_the_other_languages():
    """2026-10-31: "ARRÊTÉ PRÉSIDENTIAL Nº 094/01" (sic) was not recognised, so the French version of
    order 093/01 ran on over it; it now ends where 094/01 begins in English, and the freed lines become
    094/01's French version."""

    def line(text, page, y):
        return {"text": text, "page": page, "x0": 0, "x1": 200, "y0": y, "y1": y + 10}

    words = "text of the order " * 6
    streams = {
        "rw": [line("ITEKA RYA PEREZIDA Nº 093/01", 10, 50), line(words, 10, 100),
               line("ITEKA RYA PEREZIDA Nº 094/01", 11, 301), line(words, 11, 351)],
        "en": [line("PRESIDENTIAL ORDER Nº 093/01", 10, 50), line(words, 10, 100),
               line("PRESIDENTIAL ORDER Nº 094/01", 11, 300), line(words, 11, 350)],
        "fr": [line("ARRÊTÉ PRÉSIDENTIEL Nº 093/01", 10, 50), line(words, 10, 100), line(words, 11, 120),
               line("ARRÊTÉ PRÉSIDENTIAL Nº 094/01", 11, 302), line(words, 11, 352)],
    }  # fmt: skip
    found = [
        {"number": "093/01", "versions": {"rw": {"start": 0, "end": 2, "pages": [10, 10], "title": "093"},
                                          "en": {"start": 0, "end": 2, "pages": [10, 10], "title": "093"},
                                          "fr": {"start": 0, "end": 5, "pages": [10, 11], "title": "093"}}},
        {"number": "094/01", "versions": {"rw": {"start": 2, "end": 4, "pages": [11, 11], "title": "094"},
                                          "en": {"start": 2, "end": 4, "pages": [11, 11], "title": "094"}}},
    ]  # fmt: skip
    RG.cut_runons(streams, found)
    assert found[0]["versions"]["fr"] == {
        "start": 0,
        "end": 3,
        "pages": [10, 11],
        "title": "093",
        "cut_by_page": True,
    }
    RG.fill_by_page(streams, found)
    assert found[1]["versions"]["fr"]["start"] == 3 and found[1]["versions"]["fr"]["by_page"]


def test_signatures_printed_after_the_annexes_go_to_every_version():
    def line(text, page, k=0):
        return {"text": text, "page": page, "x0": 300, "x1": 500, "y0": 20 * k, "y1": 20 * k + 10}

    block = ["Kigali, 22/08/2024", "(sé)", "MURANGWA Yusuf", "Minister of Finance and Economic Planning",
             "Ministre des Finances et de la Planification Économique"]  # fmt: skip
    lines = {
        "fr": [line("Article 5", 7), *(line(t, 136, k) for k, t in enumerate(block))],
        "en": [line("Article 5", 7)],
    }
    spans = {"fr": [2, 136], "en": [2, 7]}
    RG.lend_signatures(lines, spans, annexes=set(range(8, 136)))
    assert spans["en"] == [2, 136] and lines["en"][-1]["text"] == "Minister of Finance and Economic Planning"


def test_a_version_is_not_cut_for_the_same_text_read_again_or_one_found_in_a_single_language():
    """2026-10-31: order 59/08.11 was read again in Kinyarwanda alone as "59/08/11"; its English and
    French versions were cut at its first page, and order 66's lost theirs."""

    def line(text, page, y):
        return {"text": text, "page": page, "x0": 0, "x1": 200, "y0": y, "y1": y + 10}

    streams = {
        "rw": [
            line("ITEKA Nº 59/08.11", 3, 50),
            line("ITEKA Nº 59/08/11", 4, 50),
            line("ITEKA Nº 70/08/11", 5, 50),
        ],
        "en": [line("ORDER Nº 59/08.11", 3, 50), line("text", 4, 60), line("text", 5, 60)],
    }
    found = [
        {
            "number": "59/08.11",
            "versions": {
                "rw": {"start": 0, "end": 1, "pages": [3, 3]},
                "en": {"start": 0, "end": 3, "pages": [3, 5]},
            },
        },
        {"number": "59/08/11", "versions": {"rw": {"start": 1, "end": 2, "pages": [4, 4]}}},
        {"number": "70/08/11", "versions": {"rw": {"start": 2, "end": 3, "pages": [5, 5]}}},
    ]
    RG.cut_runons(streams, found)
    assert found[0]["versions"]["en"]["end"] == 3 and "cut_by_page" not in found[0]["versions"]["en"]


def test_a_regulators_regulation_gives_its_number_issuer_date_enabling_laws_and_commencement():
    """2026-11-01: RURA's Regulation N°001/R/STD-CMR/RURA/018 had its number cut at the line break
    after "STD-" (its French version, printed on one line, became another work), and no issuer, maker,
    date made, enabling law or commencement read: each printed in a form not yet known."""

    def line(text, page, k):
        return {"text": text, "page": page, "x0": 0, "x1": 300, "y0": 30 * k, "y1": 30 * k + 10}

    printed = [
        "REGULATION N°001/R/STD-", "CMR/RURA/018 OF 06/07/2018", "GOVERNING UNSOLICITED", "COMMERCIAL COMMUNICATIONS",
        "The Regulatory Board;",
        "Pursuant to Law Nº09/2013 of 01/03/2013 establishing Rwanda Utilities Regulatory Authority (RURA);",
        "Pursuant to Law n°24/2016 of 18/06/2016 governing information and communication technologies;",
        "ADOPTS THE FOLLOWING REGULATION:", "Article One: Purpose of this regulation", "This regulation governs messages.",
        "This regulation shall come into force on the date of their signature by the Chairperson of the Regulatory Board.",
        "Done at Kigali on 06/07/2018",
    ]  # fmt: skip
    # The title on its page; the opening, after the contents list, on the next.
    stream = [line(t, 2 if k < 4 else 3 if k < 9 else 24, k) for k, t in enumerate(printed)]
    (entry,) = [
        e for e in RG.instruments({"en": stream, "rw": [], "fr": []}) if e["number"].startswith("001")
    ]
    assert entry["number"] == "001/R/STD-CMR/RURA/018"
    values, legal, _, evidence = RG.suggest({"en": stream}, entry, {"date": "2018-07-30"})
    assert values["issued_by"] == values["profile.maker"] == "Regulatory Board"
    assert values["event:made.date"] == "2018-07-06"
    assert [c.split(" of ")[0] for c in values["profile.made_under"]] == ["Law Nº09/2013", "Law n°24/2016"]
    assert evidence["profile.made_under"]["page"] == 3
    assert legal["event:commenced.date"]["value"] == "2018-07-06"  # on its signature: suggested, never filled


def test_a_title_in_sentence_case_keeps_a_word_beginning_with_no_and_a_bracketed_pair_of_acronyms():
    """2026-11-01: "NORMALISATION" was written "n° RMALISATION", and "(ORAN/ARSO)" lost its capitals."""
    assert (
        RG.sentence_case("LA CONSTITUTION DE L'ORGANISATION AFRICAINE DE NORMALISATION (ORAN/ARSO)")
        == "La constitution de l'organisation africaine de normalisation (ORAN/ARSO)"
    )
    assert RG.sentence_case("REGULATION NO 12/2020 ON FEES") == "Regulation n° 12/2020 on fees"


def test_a_title_never_takes_a_contents_lines_leaders_and_a_fragment_is_not_a_title():
    """2026-11-01: Regulation 005/2009's French version was titled "(DUHAMIC – ADRI) » ………30", the tail
    of a contents line, and a version found by its pages "- KOABISHI……43 - COOPEBAMU……44"."""
    assert RG.clean_title("(DUHAMIC – ADRI) » ………………………………...30") == "(DUHAMIC – ADRI) »"
    assert not RG.is_title(RG.clean_title("(DUHAMIC – ADRI) » ………30"))
    assert not RG.is_title(RG.clean_title("- KOABISHI……………43 - COOPEBAMU……44"))
    title = "REGLEMENT N° 005/2009 DU 10/12/2009 PORTANT ……… 12"
    assert RG.clean_title(title) == "REGLEMENT N° 005/2009 DU 10/12/2009 PORTANT" and RG.is_title(
        RG.clean_title(title)
    )


# --- titles as each language cites them (2026-11-16) ----------------------------------------------------


def paragraphs(*texts: str) -> list[dict]:
    return [{"kind": "paragraph", "text": text} for text in texts]


LAW_17_2013 = paragraphs(
    "This Law authorises the ratification of the Optional Protocol to the Convention against Torture "
    "and Other Cruel, Inhuman or Degrading Treatment or Punishment, adopted by the United Nations "
    "General Assembly, in New York on 18 December 2002.",
    "This Law comes into force on the date of its publication in the Official Gazette of the Republic "
    "of Rwanda.",
)


def test_a_title_keeps_the_names_its_text_writes_with_capitals():
    printed = (
        "LAW N° 17/2013 OF 25/03/2013 AUTHORISING THE RATIFICATION OF THE OPTIONAL PROTOCOL TO THE "
        "CONVENTION AGAINST TORTURE AND OTHER CRUEL, INHUMAN OR DEGRADING TREATMENT OR PUNISHMENT, "
        "ADOPTED BY THE UNITED NATIONS GENERAL ASSEMBLY, IN NEW YORK ON 18 DECEMBER 2002"
    )
    assert RG.cited_title(printed, RG.names_in(LAW_17_2013), "en") == (
        "Law n° 17/2013 of 25/03/2013 authorising the ratification of the Optional Protocol to the "
        "Convention against Torture and Other Cruel, Inhuman or Degrading Treatment or Punishment, "
        "adopted by the United Nations General Assembly, in New York on 18 December 2002"
    )


def test_what_a_text_capitalises_only_for_beginning_a_sentence_is_no_name():
    names = RG.names_in(
        paragraphs(
            "The Minister in charge of finance shall publish the list. The list is kept by the Minister.",
            "This Law establishes the Rwanda Revenue Authority (RRA). Kigali is its seat; Kigali hosts it.",
            "ADOPTE la présente loi.",
        )
    )
    assert "the" not in names and "this" not in names and "the minister" not in names
    assert names["minister"] == "Minister"  # capitalised twice past a sentence's start, never lowered
    assert names["rwanda revenue authority"] == "Rwanda Revenue Authority"
    assert names["rra"] == "RRA"  # introduced in brackets
    assert "adopte" not in names  # a formula printed in capitals is no acronym
    assert "kigali" not in names  # each time a sentence's first word


def test_a_title_keeps_its_roman_numerals_and_a_dates_month():
    assert RG.cited_title("XX. RESOLUTION ADOPTED BY THE GENERAL ASSEMBLY", {}, "en") == (
        "XX. resolution adopted by the general assembly"
    )
    assert RG.cited_title("MIX OF FEES OF 12 MAY 2020", {}, "en") == "Mix of fees of 12 May 2020"


def test_an_english_treaty_is_cited_in_title_case_and_keeps_its_texts_acronyms():
    names = RG.names_in(paragraphs("the International Centre (ICCROM) is established in Rome by members."))
    assert RG.cited_title(
        "STATUTES OF THE INTERNATIONAL CENTRE FOR THE STUDY OF THE PRESERVATION AND RESTORATION OF "
        "CULTURAL PROPERTY ICCROM",
        names,
        "en",
        treaty=True,
    ) == (
        "Statutes of the International Centre for the Study of the Preservation and Restoration of "
        "Cultural Property ICCROM"
    )
    assert RG.cited_title(
        "AMENDMENT TO ARTICLE 109 OF THE CHARTER OF THE UNITED NATIONS", {}, "en", True
    ) == ("Amendment to Article 109 of the Charter of the United Nations")


def test_a_treaty_title_printed_in_mixed_case_lowers_its_small_words_and_writes_no():
    # RLRC's file names and covers print these in mixed case, which kept their capitals before 2026-11-18.
    assert (
        RG.cited_title(
            "Protocol On Cooperation between The Government of the Republic of Rwanda And The Government of Egypt",
            {},
            "en",
            treaty=True,
        )
        == "Protocol on Cooperation between the Government of the Republic of Rwanda and the Government of Egypt"
    )
    assert (
        RG.cited_title(
            "Protocol On Marks within The Framework Of The African Regional Intellectual Property Organisation (ARIPO)",
            {},
            "en",
            treaty=True,
        )
        == "Protocol on Marks within the Framework of the African Regional Intellectual Property Organisation (ARIPO)"
    )
    assert RG.cited_title("Convention Nº 155 concerning Occupational Safety", {}, "en", True) == (
        "Convention No. 155 concerning Occupational Safety"
    )
    assert RG.cited_title("Holidays with Pay Convention, 1936 (Nº. 52)", {}, "en", True) == (
        "Holidays with Pay Convention, 1936 (No. 52)"
    )
    # At the start, after a dash or colon, and in "The Hague", a capital stays.
    assert RG.cited_title("Convention on Disputes signed at The Hague", {}, "en", True) == (
        "Convention on Disputes signed at The Hague"
    )
    assert RG.cited_title("C062 - The Safety Provisions Convention", {}, "en", True) == (
        "C062 - The Safety Provisions Convention"
    )


def test_a_un_resolution_printed_over_two_lines_is_titled_by_its_number_session_and_subject():
    def cover(*texts):
        return [
            {"text": t, "page": 1, "x0": 0, "x1": 1, "y0": 30 * k, "y1": 30 * k + 10, "cover": True}
            for k, t in enumerate(texts)
        ]

    versions = {
        "en": cover(
            "XX. RESOLUTION ADOPTED BY THE GENERAL ASSEMBLY",
            "2101. AMENDMENT TO ARTICLE 109 OF THE CHARTER OF THE UNITED NATIONS",
            "Adopted in New York, on 20 December 1965",
        ),
        "rw": cover(
            "XX. UMWANZURO WEMEJWE N’INTEKO RUSANGE",
            "2101. IVUGURURWA KU NGINGO YA 109 Y'AMASEZERANO MPUZAMAHANGA",
        ),
    }
    assert RG.printed_title(versions, ("en",))[0] == (
        "RESOLUTION 2101 (XX) ADOPTED BY THE GENERAL ASSEMBLY: AMENDMENT TO ARTICLE 109 OF THE CHARTER OF "
        "THE UNITED NATIONS"
    )
    title = RG.printed_title(versions, ("rw",))[0]
    assert title.startswith("UMWANZURO 2101 (XX) WEMEJWE N’INTEKO RUSANGE: IVUGURURWA KU NGINGO YA 109")


def test_each_language_of_an_annex_is_titled_by_its_own_heading_not_its_text():
    def lines(*texts):
        return [{"text": t, "page": 9, "x0": 0, "x1": 1, "y0": k, "y1": k + 1} for k, t in enumerate(texts)]

    assert (
        RG.annex_heading(
            lines("UMUGEREKA WA IV", "UBURYO BWO GUTANGA IBIREGO", "1. Igihugu kiri muri aya Masezerano")
        )
        == "UMUGEREKA WA IV UBURYO BWO GUTANGA IBIREGO"
    )
    # a running head over two lines, its date alone on the second, is no heading
    assert RG.annex_heading(
        lines("Official Gazette n° Special", "of 30/06/2023", "STATE REVENUES", "Item")
    ) == ("STATE REVENUES")
    assert RG.annex_heading(lines("ANNEX THE MANIFESTO", "PREAMBLE", "We, the Heads of State,")) == (
        "ANNEX THE MANIFESTO"
    )
    assert RG.annex_heading(lines("lowercase text first", "MORE")) == "lowercase text first"
    from ingestion import rwanda

    annex = {
        "title": "UMUGEREKA WA IV …",
        "headings": {
            "en": "ANNEX IV: COMPLAINTS PROCEDURE AND SETTLEMENT OF DISPUTES",
            "fr": "PROCEDURE DE PLAINTES",
        },
    }
    assert rwanda.annex_title(annex, "en", [], "agreement") == (
        "Annex IV: Complaints Procedure and Settlement of Disputes"
    )
    assert rwanda.annex_title(annex, "fr", [], "agreement") == "Annex: Procédure de plaintes"
    assert rwanda.annex_title({"title": "ANNEX I: 2023/2024", "headings": {}}, "en", [], "law") == (
        "Annex I: 2023/2024"
    )


def test_french_and_kinyarwanda_titles_keep_the_capitals_their_own_texts_write():
    french = paragraphs(
        "Il est créé l'Office rwandais des recettes, ci-après dénommé l'Office. Le siège de l'Office est à "
        "Kigali, au Rwanda, membre de la Communauté d'Afrique de l'Est."
    )
    assert RG.cited_title(
        "LOI N° 08/2009 DU 27/04/2009 PORTANT CRÉATION DE L'OFFICE RWANDAIS DES RECETTES DANS LA "
        "COMMUNAUTÉ D'AFRIQUE DE L'EST",
        RG.names_in(french),
        "fr",
    ) == (
        "Loi n° 08/2009 du 27/04/2009 portant création de l'Office rwandais des recettes dans la "
        "Communauté d'Afrique de l'Est"
    )
    kinyarwanda = paragraphs("Iri teka rigena abagize Umutwe w'Abadepite n'Inteko Ishinga Amategeko.")
    assert (
        RG.cited_title(
            "ITEKA RYA PEREZIDA N° 23/01 RYO KUWA 30/04/2013 RIGENA ABAGIZE UMUTWE W'ABADEPITE",
            RG.names_in(kinyarwanda),
            "rw",
        )
        == "Iteka rya Perezida n° 23/01 ryo kuwa 30/04/2013 rigena abagize Umutwe w'Abadepite"
    )


def test_an_instrument_cited_by_its_number_is_named_as_it_is_cited_in_english_not_in_french():
    names = RG.names_in(paragraphs("the text reads Bis in a number: Law n° 13 Bis/2009, as Bis is printed."))
    assert RG.cited_title(
        "LAW N° 008/2025 OF 17/03/2025 AMENDING LAW N° 13 BIS/2009 OF 16/06/2009", names, "en"
    ) == ("Law n° 008/2025 of 17/03/2025 amending Law n° 13 bis/2009 of 16/06/2009")
    assert RG.cited_title("LOI N° 008/2025 DU 17/03/2025 MODIFIANT LA LOI N° 066/2024", {}, "fr") == (
        "Loi n° 008/2025 du 17/03/2025 modifiant la loi n° 066/2024"
    )


def test_an_english_treatys_title_keeps_its_prepositions_in_lower_case():
    assert RG.cited_title(
        "CO-OPERATION AGREEMENT BETWEEN NORTHERN CORRIDOR COUNTRIES IN COMBATING TERRORISM", {}, "en", True
    ) == ("Co-operation Agreement between Northern Corridor Countries in Combating Terrorism")


def test_a_kinyarwanda_name_begins_at_a_word_its_text_never_writes_in_lower_case():
    names = RG.names_in(
        paragraphs(
            "Iri tegeko rigena imikorere y'inzego. Rigena Imikorere by'Urwego rw'Igihugu rushinzwe intwari.",
        ),
        "rw",
    )
    assert names.get("urwego rw'igihugu") == "Urwego rw'Igihugu"
    assert "imikorere by'urwego rw'igihugu" not in names


def test_a_law_and_an_order_with_the_same_number_in_one_issue_are_two_instruments():
    """Consolidated findings item 44: two instruments numbered alike became one work, and the second
    disappeared."""
    header = "Official Gazette n° 11 Bis of 16/03/2026"
    law_page = page(
        ["ITEGEKO N° 009/2026 RYO KU WA", "12/03/2026 RIGENGA INGERO", "Twebwe, EXAMPLE Name,", *RW],
        ["LAW N° 009/2026 OF 12/03/2026", "GOVERNING EXAMPLES", "We, EXAMPLE Name,", *EN],
        ["LOI N° 009/2026 DU 12/03/2026", "RÉGISSANT LES EXEMPLES", "Nous, EXAMPLE Name,", *FR],
        header=header,
    )
    order_page = page(
        [
            "ITEKA RYA MINISITIRI W’INTEBE N° 009/2026",
            "RYO KU WA 12/03/2026 RISHYIRAHO",
            "Minisitiri w’Intebe,",
            *RW,
        ],
        [
            "PRIME MINISTER’S ORDER N° 009/2026 OF",
            "12/03/2026 APPOINTING EXAMPLES",
            "The Prime Minister,",
            *EN,
        ],
        [
            "ARRÊTÉ DU PREMIER MINISTRE N° 009/2026",
            "DU 12/03/2026 PORTANT NOMINATION",
            "Le Premier Ministre,",
            *FR,
        ],
        header=header,
    )
    found = RG.instruments(RG.streams(RG.split_issue([law_page, order_page])))
    assert [(f["kind"], f["number"]) for f in found] == [
        ("law", "009/2026"),
        ("prime_ministers_order", "009/2026"),
    ]
    assert all(set(f["versions"]) == {"rw", "en", "fr"} for f in found)
    assert found[0]["versions"]["en"]["pages"] == [1, 1] and found[1]["versions"]["en"]["pages"] == [2, 2]


def test_one_instrument_named_by_different_kinds_in_its_languages_stays_one():
    """Kinyarwanda's "AMABWIRIZA" reads as regulations and its English "INSTRUCTIONS" as instructions:
    one instrument (Gazette of 01/11/2016, n° 01/11/AG/16), not two one-language works, and an
    instruction, as English and French say. French names who gives it before the number."""
    header = "Official Gazette n° 45 of 07/11/2016"
    auditor = page(
        [
            "AMABWIRIZA Y’UMUGENZUZI MUKURU Nº 01/11/AG/16",
            "YO KUWA 01/11/2016 ASHYIRAHO",
            "Umugenzuzi Mukuru,",
            *RW,
        ],
        [
            "INSTRUCTIONS Nº 01/11/AG/16 OF 01/11/2016",
            "DETERMINING THE ORGANISATION",
            "The Auditor General,",
            *EN,
        ],
        [
            "INSTRUCTIONS DE L’AUDITEUR GENERAL Nº",
            "01/11/AG/16 DU 01/11/2016 DETERMINANT",
            "L’Auditeur Général,",
            *FR,
        ],
        header=header,
    )
    minister = page(
        ["AMABWIRIZA YA MINISITIRI W’UBUREZI N°002/2010", "YO KUWA 09/12/2010 AGENGA", "Minisitiri,", *RW],
        ["MINISTERIAL INSTRUCTIONS N°002/2010 OF", "09/12/2010 REGULATING LITERACY", "The Minister,", *EN],
        ["INSTRUCTIONS MINISTERIELLES N°002/2010", "DU 09/12/2010 REGISSANT", "Le Ministre,", *FR],
        header=header,
    )
    found = RG.instruments(RG.streams(RG.split_issue([auditor, minister])))
    assert [(f["kind"], f["number"]) for f in found] == [
        ("instructions", "01/11/AG/16"),
        ("instructions", "002/2010"),
    ]
    assert all(set(f["versions"]) == {"rw", "en", "fr"} for f in found)
    assert found[1]["versions"]["fr"]["pages"] == [2, 2]


def test_a_work_holding_another_works_pages_in_one_file_is_reported_and_its_own_annexes_are_not():
    from ingestion.rwanda import enclosed_works

    def doc(id_, pages, work=None, language="en", source="gazette.pdf"):
        return {"id": id_, "work": work or id_, "pages": pages, "language": language, "source_object": source}

    documents = [
        doc("rw-law-1-en", [1, 20]),
        doc("rw-law-1-annex-1-en", [15, 20], work="rw-law-1-en"),  # its own annex: by design
        doc("rw-order-2-en", [5, 8]),  # inside the law's pages: one of them took the other's
        doc("rw-order-2-fr", [5, 8], language="fr"),  # another language: not compared with the English
        doc("rw-order-3-en", [5, 8], source="other.pdf"),  # another file
        doc("rw-order-4-en", [21, 25]),
    ]
    [problem] = enclosed_works(documents)
    assert problem.startswith("rw-law-1-en (pages 1-20) holds the pages of rw-order-2-en (5-8)")


def test_kinyarwandas_no_is_a_word_and_a_titles_apostrophe_is_kept():
    # "NO" is Kinyarwanda's "and" unless a number follows it.
    assert RG.sentence_case("AMASEZERANO YEREKEYE GUKUMIRA NO GUHANA IBYAHA") == (
        "Amasezerano yerekeye gukumira no guhana ibyaha"
    )
    assert (
        RG.sentence_case("ITEGEKO NO 4/2010 RYO KU WA 01/02/2010") == "Itegeko n° 4/2010 ryo ku wa 01/02/2010"
    )
    assert RG.sentence_case("PRIME MINISTER’S ORDER N° 121/03 OF 30/04/2013") == (
        "Prime Minister’s Order n° 121/03 of 30/04/2013"
    )
    assert RG.cited_title(
        "DECLARATION RECOGNISING THE RIGHT TO A FLAG OF STATES HAVING NO SEA-COAST", {}, "en", True
    ) == ("Declaration Recognising the Right to a Flag of States Having No Sea-Coast")


def test_an_instrument_an_amending_title_names_on_its_next_line_does_not_begin_there():
    """Gazette n° Special of 21/05/2020: over the contents, Instructions n° 001/INSTR/MOJ/AG/20 are
    titled without "N°", and the instructions they amend are named on a line of their own. Taken
    for an opening, that line made a two-page "612/08.11" in every language, which took the place of
    the real one (83 pages, another file) and left 001/INSTR/MOJ/AG/20 one page in Kinyarwanda."""
    header = "Official Gazette nº 21 of 21/05/2020"  # shorter than printed, to sit over one column
    contents = page(
        [
            "AMABWIRIZA YA MINISITIRI Nº",
            "001/INSTR/MOJ/AG/20 YO KU WA",
            "20/05/2020 AHINDURA AMABWIRIZA",
            "YA MINISITIRI N° 612/08.11 YO KU WA",
            "ISHAKIRO",
        ],
        [
            "MINISTERIAL INSTRUCTIONS",
            "001/INSTR/MOJ/AG/20 OF 20/05/2020",
            "AMENDING MINISTERIAL",
            "INSTRUCTIONS N° 612/08.11 OF",
            "16/04/2014 SETTING UP MODALITIES",
            "TABLE OF CONTENTS",
        ],
        [
            "INSTRUCTIONS MINISTÉRIELLES",
            "001/INSTR/MOJ/AG/20 DU 20/05/2020",
            "PORTANT MODIFICATION DES",
            "INSTRUCTIONS MINISTÉRIELLES N°",
            "612/08.11 DU 16/04/2014 PORTANT",
            "TABLE DES MATIÈRES",
        ],
        header=header,
    )
    body = page(
        ["AMABWIRIZA YA MINISITIRI Nº", "001/INSTR/MOJ/AG/20 YO KU WA", "20/05/2020 AHINDURA", *RW],
        ["MINISTERIAL INSTRUCTIONS Nº", "001/INSTR/MOJ/AG/20 OF 20/05/2020", "AMENDING", *EN],
        ["INSTRUCTIONS MINISTÉRIELLES Nº", "001/INSTR/MOJ/AG/20 DU 20/05/2020", "PORTANT", *FR],
        header=header,
    )
    found = RG.instruments(RG.streams(RG.split_issue([contents, body])))
    assert [(f["kind"], f["number"]) for f in found] == [("instructions", "001/INSTR/MOJ/AG/20")]
    assert set(found[0]["versions"]) == {"rw", "en", "fr"}


def test_a_letter_spaced_amending_line_goes_on_over_the_next():
    """Gazette n° 11 of 01/06/2008: the title of Organic Law n° 13/2008, begun on the cover, goes on
    "CO MP LE ME NTING O RG ANIC / LAW N° 16/2004 OF 19/06/2004 …" over its contents. The law it
    amends does not begin there."""
    lines = [
        {"text": text, "page": 2}
        for text in (
            "CO MP LE ME NTING O RG ANIC",
            "LAW N° 16/2004 OF 19/06/2004",
            "ESTABLISHING THE",
            "TABLE OF CONTENTS",
        )
    ]
    assert RG.openings(lines, "en") == []
    # A letter-spaced line that does not amend is no reason: the law below it begins there.
    lines[0]["text"] = "RE P UB L I C O F RWANDA"
    assert [o["number"] for o in RG.openings(lines, "en")] == ["16/2004"]


def test_only_the_line_just_above_in_its_column_goes_on():
    """Gazette of 2008 with Laws n° 26–28/2008, its three columns read as one: the English "AUTHORISING
    THE" sits beside the French "LOI N° 28/2008", a little higher, not above it. The French law begins
    there; only a line overlapping it, just above, would carry the title on."""

    def line(text, x0, y0):
        return {"text": text, "page": 9, "x0": x0, "x1": x0 + 157, "y0": y0, "y1": y0 + 9}

    lines = [
        line("AUTHORISING THE", 242.0, 699.7),
        line("LOI N° 28/2008 DU 23/07/2008", 409.0, 705.7),
        line("AUTORISANT LE RETRAIT", 409.0, 716.7),
        line("TABLE DES MATIERES", 409.0, 727.7),
    ]
    assert [o["number"] for o in RG.openings(lines, "fr")] == ["28/2008"]
    lines[0] = line("PORTANT RATIFICATION DE LA", 409.0, 694.7)  # just above, in the same column
    assert RG.openings(lines, "fr") == []


def test_an_amendment_of_the_constitution_begins_at_the_constitution_heading():
    """Gazette of 17/06/2010: "AMENDMENT N° 04 OF 17/06/2010 OF / THE CONSTITUTION OF THE REPUBLIC …".
    The amendment is read from the Constitution's heading, which begins it although the line above
    ends in "OF". The same heading in an enacting formula ("… PROMULGUONS LA REVISION DE LA /
    CONSTITUTION …") begins nothing."""

    def lines(*texts):
        return [{"text": text, "page": 2} for text in texts]

    amendment = lines(
        "AMENDMENT N° 04 OF 17/06/2010 OF",
        "THE CONSTITUTION OF THE",
        "REPUBLIC OF RWANDA OF 04 JUNE",
        "2003",
        "TABLE OF CONTENTS",
    )
    assert [o["kind"] for o in RG.openings(amendment, "en")] == ["constitution"]
    revision = lines(
        "REVISION DU 13/8/2008 DE", "LA CONSTITUTION DE LA", "REPUBLIQUE DU RWANDA du", "04 JUIN 2003"
    )
    assert [o["kind"] for o in RG.openings(revision, "fr")] == ["constitution"]
    # Headed on one line, in each language (Gazette of 08/12/2005; the RLRC copy of revision n° 1
    # reads "RYO" as "RVO"). Before, only the French was found, by the enacting formula under it.
    for language, heading in (
        ("en", "AMENDMENT N° 02 OF 08/12/2005 OF THE CONSTITUTION OF THE REPUBLIC OF RWANDA OF"),
        ("fr", "REVISION N° 02 DU 08/12/2005 DE LA CONSTITUTION DE LA REPUBLIQUE DU RWANDA DU 04"),
        ("rw", "IVUGURURA N° 02 RYO KUWA 08/12/2005 RY’ITEGEKO NSHINGA RYA REPUBULIKA Y’U"),
        ("rw", "IVUGURURA N° 1 RVO KU WA 02/12/2003 RY’ITEGEKO NSHINGA RYA REPUBULIKA Y’U"),
    ):
        found = RG.openings(lines(heading, "JUIN 2003", "Nous, KAGAME Paul,"), language)
        assert [(o["kind"], o["page"]) for o in found] == [("constitution", 2)], heading
    formula = lines(
        "LE PARLEMENT A ADOPTE ET NOUS SANCTIONNONS, PROMULGUONS LA REVISION DE LA",
        "CONSTITUTION DE LA REPUBLIQUE DU RWANDA DU 04 JUIN 2003 TELLE QUE REVISEE A",
        "CE JOUR",
    )
    assert RG.openings(formula, "fr") == []


def _filled(columns: list[list[str]], spans: list[tuple[float, float]], across=()) -> dict:
    """A page whose lines fill their columns up to the gutter, and lines set `across` a gutter (x, y, text)."""
    words = []

    def put(text, x, y, limit=None):
        for word in text.split():
            width = 5.0 * len(word)
            if limit is not None and x + width > limit:
                break
            words.append({"xmin": x, "ymin": y, "xmax": x + width, "ymax": y + 10, "text": word})
            x += width + 4

    for (x0, x1), lines in zip(spans, columns, strict=True):
        for k, line in enumerate(lines):
            put(line, x0, 70.0 + 14 * k, x1)
    for x, y, text in across:
        put(text, x, y)
    return {"width": WIDTH, "height": HEIGHT, "words": words}


def test_a_page_whose_gutter_a_line_across_hides_is_read_by_the_three_columns_before_it():
    """Gazette n° special of 20/05/2010, pages 25-26: a line set across the narrow gutter between English
    and French hid it, so the page measured two columns and its English was read as French. The English
    body of Presidential Order n° 06/01 reached no document."""
    rw = "Ingingo zose z’amateka abanziriza iri kandi zinyuranyije na ryo zivanyweho kandi ntizikurikizwa"
    en = "All prior provisions contrary to this Order are hereby repealed and shall cease to apply"
    fr = "Toutes les dispositions antérieures contraires au présent arrêté sont abrogées et cessent"
    columns = [
        ["Ingingo ya 3: Ivanwaho ry’ingingo", *[rw] * 8],
        ["Article 3: Repealing provision", *[en] * 8],
        ["Article 3: Disposition abrogatoire", *[fr] * 8],
    ]
    spans = [(70.0, 290.0), (300.0, 512.0), (520.0, 770.0)]
    before = _filled(columns, spans)
    hidden = _filled(columns, spans, across=[(470.0, 200.0, "Kigali 12/09/2022")])
    split = RG.split_issue([before, hidden])[1]
    assert [c["language"] for c in split["columns"]] == ["rw", "en", "fr"]
    assert split["columns"][1]["lines"][0]["text"] == "Article 3: Repealing provision"
    # Both gutters hidden: the page measured one column, and is read by the three as well (Prime Minister's
    # Order n° 028/03 of 2018, page 99).
    one = _filled(
        columns, spans, across=[(250.0, 200.0, "Kigali 12/09/2022"), (470.0, 228.0, "Kigali 12/09/2022")]
    )
    split = RG.split_issue([before, one])[1]
    assert [c["language"] for c in split["columns"]] == ["rw", "en", "fr"]
    # A page with no three languages around it keeps its own two columns.
    assert len(RG.split_issue([hidden])[0]["columns"]) == 2
    # It takes the columns of the page whose gutter lies where its own does, after it as well as before:
    # an earlier page set 20 pt to the right would cut its French title (Gazette of 12/11/2022, page 16).
    shifted = _filled(columns, [(90.0, 310.0), (320.0, 532.0), (540.0, 790.0)])
    split = RG.split_issue([shifted, hidden, before])[1]
    assert [(c["language"], c["x0"]) for c in split["columns"]] == [
        ("rw", 69.5),
        ("en", 298.9),
        ("fr", 519.9),
    ]


def test_a_version_of_title_and_contents_goes_on_under_its_title_reprinted_with_a_spoilt_number_or_date():
    """Iteka rya Minisitiri n° 001/08.11 (2014) reprinted its title over the body "N°° 001/08.11"; Regulation
    n° 03/2017 of the National Bank printed "OF 22/02/2017" over its contents and "OF 20/02/2017" over its
    body. Each reprint began an instrument of its own: the first held the contents alone."""

    def lines(*texts):
        return [{"text": t, "page": 1 + k // 4} for k, t in enumerate(texts)]

    order = lines(
        "ITEKA RYA MINISITIRI N° 001/08.11 RYO KU WA 11/02/2014 RIGENA AMAFARANGA",
        "ISHAKIRO",
        "Ingingo ya mbere: Icyo iri teka rigamije",
        "ITEKA RYA MINISITIRI N°° 001/08.11 RYO KU WA 11/02/2014 RIGENA AMAFARANGA",
        "Minisitiri w’Ubutabera;",
        "ATEGETSE:",
        "Ingingo ya mbere: Icyo iri teka rigamije",
    )
    found = RG.instruments({"rw": order, "en": [], "fr": []})
    assert [(f["number"], f["versions"]["rw"]["start"], f["versions"]["rw"]["end"]) for f in found] == [
        ("001/08.11", 0, 7)
    ]
    # Of two numbers that agree, the one printed whole, over the contents or over the body.
    for first, second in (("N007/03", "N° 007/03"), ("N° 004/MININTER/11", "N° 04/MININTER/11")):
        order = lines(
            f"PRIME MINISTER’S ORDER {first} OF 29/01/2019 APPOINTING A DIRECTOR",
            "TABLE OF CONTENTS",
            "Article One: Appointment",
            f"PRIME MINISTER’S ORDER {second} OF 29/01/2019 APPOINTING A DIRECTOR",
            "We, EXAMPLE Name,",
            "Article One: Appointment",
        )
        found = RG.instruments({"rw": [], "en": order, "fr": []})
        assert [f["number"] for f in found] == [max(first, second, key=len).split()[-1].removeprefix("N")]
    regulation = lines(
        "REGULATION OF THE NATIONAL BANK OF RWANDA N O 03/2017 OF 22/02/2017 ON SANCTIONS",
        "TABLE OF CONTENTS",
        "Article One: Purpose",
        "REGULATION OF THE NATIONAL BANK OF RWANDA N O 03/2017 OF 20/02/2017 ON SANCTIONS",
        "The National Bank of Rwanda decrees:",
        "Article One: Purpose",
    )
    found = RG.instruments({"rw": [], "en": regulation, "fr": []})
    assert [(f["kind"], f["number"], f["versions"]["en"]["end"]) for f in found] == [
        ("regulations", "03/2017", 6)
    ]


def test_a_regulation_names_its_issuer_before_its_number_and_a_dated_law_stays_dated():
    en = RG.OPENING["en"].match("REGULATION OF THE NATIONAL BANK OF RWANDA N O 03/2017 OF 22/02/2017 ON")
    fr = RG.OPENING["fr"].match("REGLEMENT DE LA BANQUE NATIONALE DU RWANDA N° 03/2017 DU 22/02/2017")
    assert en.group(2) == "03/2017" and fr.group(2) == "03/2017"
    mines = RG.OPENING["fr"].match(
        "RÈGLEMENTS DU DIRECTEUR GÉNÉRAL EN CHEF N° 006/MINES/RMB/2019 DU 18/07/2019"
    )
    assert mines.group(2) == "006/MINES/RMB/2019"
    assert RG.OPENING["fr"].match("ARRÊTÉ DU PREMIER MINISTRE N° 079/03 DU 26/07/2019").group(2) == "079/03"
    dated = RG.OPENING["en"].match("LAW OF 19 FEBRUARY 1964 ON THE NORTHERN PROVINCE")
    assert dated.group(2) is None


def test_the_capital_market_authoritys_regulations_open_in_each_language():
    """Gazette n° 53 bis of 31/12/2012: regulation 13 was found in Kinyarwanda only, 12 not at all."""
    for language, title, number in (
        ("en", "CAPITAL MARKET REGULATION Nº11 ESTABLISHING THE COMPENSATION", "11"),
        ("en", "CAPITAL MARKET REGULATION Nº 12 ON INSTITUTIONS", "12"),
        ("fr", "DIRECTIVES Nº13 REGISSANT L’EMISSION DES TITRE A REVENU FIXE", "13"),
        ("rw", "AMABWIRIZA AGENGA ISOKO RY’IMIGABANE Nº 11 ASHYIRAHO IKIGEGA", "11"),
    ):
        match = RG.OPENING[language].match(title)
        assert match and match.group(2) == number, title
        assert RG.KIND[match.group(1).replace("Nº", "").strip()] == "regulations"
    # A practice direction stays one: "DIRECTIVES PRATIQUES" is matched first.
    pratiques = RG.OPENING["fr"].match("DIRECTIVES PRATIQUES N° 01/2019 DU 05/12/2019")
    assert RG.KIND[pratiques.group(1)] == "practice_direction"
    # Kinyarwanda's "AGENGA" names what the rules govern only where a number follows.
    assert not RG.OPENING["rw"].match("AMABWIRIZA AGENGA ISOKO RY’IMARI N’IMIGABANE")
    # Its guidelines (Gazette of 2023: the French alone was found, and the other languages' regulation ran
    # on over them), and the Financial Intelligence Unit's directive.
    for language, title in (
        ("en", "GUIDELINES N° 002/CMA_G/2023 OF 27/04/2023 GOVERNING"),
        ("fr", "DIRECTIVES N° 002/CMA_G/2023 DU 27/04/2023 RÉGISSANT"),
        ("rw", "IMIRONGO NGENDERWAHO N° 002/CMA_G/2023 YO KU WA 27/04/2023"),
        ("en", "DIRECTIVE N O 01/2017 OF 02/10/2017 OF"),
    ):
        match = RG.OPENING[language].match(title)
        assert match and RG.KIND[match.group(1)] == "regulations", title


def test_a_heading_printed_with_a_reversed_apostrophe_or_none_opens_its_instrument():
    """Gazette n° 08 of 24/02/2014 printed "PRIME MINISTER‟S ORDER" and "W‟INTEBE" (U+201F), and "PRIME MINISTER
    ORDER": its Prime Minister's orders were found in French only."""

    def line(text, k):
        return {
            "text": text,
            "page": 1 + k // 20,
            "x0": 0,
            "y0": 20 * (k % 20),
            "x1": 200,
            "y1": 20 * (k % 20) + 10,
        }

    for language, title in (
        ("en", "PRIME MINISTER‟S ORDER N°17/03 OF 12/02/2014 APPOINTING A DIRECTOR"),
        ("en", "PRIME MINISTER ORDER N° 29/03 OF 19/02/2014 DETERMINING SUBSCRIPTION"),
        ("rw", "ITEKA RYA MINISITIRI W‟INTEBE N°17/03 RYO KU WA 12/02/2014 RISHYIRAHO"),
    ):
        found = RG.openings([line(title, 0), line("The Prime Minister;", 1)], language)
        assert [(f["kind"], f["number"]) for f in found] == [
            ("prime_ministers_order", title.split("N°")[1].split()[0])
        ]
        assert found[0]["title"].startswith(title[:20])  # the title as printed


def test_of_a_number_printed_twice_the_one_with_more_figures_is_kept():
    """Iteka rya Perezida n° 56/01 (2014) printed again over its body "N°56/RYO KU": it stays 56/01."""
    assert RG._number_weight("56/01") > RG._number_weight("56/RYO")
    assert RG._number_weight("007/03") > RG._number_weight("07/03")
    assert RG._number_weight("004/MININTER/11") > RG._number_weight("04/MININTER/11")


def test_the_commissioner_generals_rules_and_directives_open_over_two_lines():
    """Official Gazette of 2020 (Rwanda Revenue Authority, n° 001 to 005/2020): "COMMISSIONER GENERAL RULES Nº
    004/2020" and "DIRECTIVES DU COMMISSAIRE GENERAL" over two lines were not read, so the English and French of
    n° 003/2020 held n° 004 and n° 005 as well."""

    def line(text, k):
        return {"text": text, "page": 1, "x0": 0, "y0": 20 * k, "x1": 200, "y1": 20 * k + 10}

    for language, heading in (
        ("en", ("COMMISSIONER GENERAL RULES Nº", "00 4/2020 OF 05/08/2020 DETERMINING")),
        ("en", ("COMMISSIONER GENERAL", "DIRECTIVES Nº 003/2020 OF 05/08/2020")),
        ("fr", ("DIRECTIVES DU COMMISSAIRE", "GENERAL Nº 00 4/2020 OF 05/08/2020")),
        ("rw", ("IMIRONGO NGENDERWAHO", "N° 002/CMA_G/2023 YO KU WA 27/04/2023")),
    ):
        found = RG.openings(
            [line(heading[0], 0), line(heading[1], 1), line("Article One: Objective", 2)], language
        )
        assert [f["kind"] for f in found] == ["regulations"], heading
        assert found[0]["title"].startswith(heading[0])


def test_a_numbers_sign_printed_twice_is_read_once():
    """A sign printed twice, "N° N°23bis/03" (2008), "Nº Nº03/03" (2010), "N° N° 013/03" (2024): the second was read into the
    number, so the languages' numbers differed and one version was split in two."""
    for language, title, number in (
        ("en", "PRIME MINISTER’S ORDER N° N°23bis/03 OF 22/07/2008 APPOINTING", "N°23bis/03"),
        ("rw", "ITEKA RYA MINISITIRI W’INTEBE Nº Nº03/03 RYO KUWA 26/02/2010", "Nº03/03"),
        ("rw", "ITEKA RYA MINISITIRI W’INTEBE N° N° 013/03 RYO KU WA 25/03/2024", "N° 013/03"),
    ):
        match = RG.OPENING[language].match(title)
        assert match and match.group(2) == number.split("°")[-1].split("º")[-1].strip(), title


def test_an_accented_arrete_and_a_minister_ended_by_a_comma_begin_the_body():
    """Arrêté ministériel n° 2093/08.25 (2015) printed "ARRÊTÉ :" and "Le Ministre de la Justice/Garde des
    Sceaux," and its title over the body without spaces: its articles stayed contents entries."""
    assert RG.BODY.match("ARRÊTÉ :") and RG.BODY.match("ARRETE:")
    assert RG.PREAMBLE.match("Le Ministre de la Justice/Garde des Sceaux,")
    lines = [
        {"text": t, "page": 1, "x0": 0, "y0": 20 * k, "x1": 200, "y1": 20 * k + 10}
        for k, t in enumerate(
            (
                "ARRÊTÉ MINISTÉRIEL N°2093/08.25 DU 27/10/2015 PORTANT AUTORISATION DE CHANGEMENT DE NOMS",
                "TABLE DES MATIERES",
                "Article premier: Autorisation de changement de noms",
                "ARRÊTÉMINISTÉRIELN°2093/08.25 DU 27/10/2015 PORTANT AUTORISATION",
                "Le Ministre de la Justice/Garde des Sceaux,",
                "Vu la Constitution de la République du Rwanda;",
                "ARRÊTÉ :",
                "Article premier: Autorisation de changement de noms",
            )
        )
    ]
    nodes = RG.structure(lines, "fr")
    kinds = [n["kind"] for n in nodes if n.get("article")]
    assert kinds[-1] == "heading"


def test_annex_closing_attestation_and_trailing_seal_stay_in_annex():
    def page(n, lines, lang="en"):
        return {"page": n, "columns": [{"language": lang, "lines": [{"text": t} for t in lines]}]}

    split = [
        page(70, ["LAW N° 045/2026 OF 10/01/2026 APPROVING RATIFICATION", "Article One: Approval"]),
        page(71, ["ANNEX TO LAW N° 045/2026", "Agreement text..."]),
        page(75, ["LAW N° 045/2026 OF 10/01/2026", "Seen to be annexed to Law n° 045/2026 of 10/01/2026"]),
        page(
            76,
            [
                "Kigali, 10/01/2026",
                "Paul KAGAME",
                "President of the Republic",
                "Seen and sealed with the Seal of the Republic",
            ],
        ),
        page(77, ["LAW N° 046/2026 OF 10/01/2026 ON SOMETHING ELSE", "Article One: Scope"]),
    ]
    roles = RG.annex_pages(split)
    assert roles == {71: 1, 75: 1, 76: 1}
    assert 70 not in roles and 77 not in roles


def _trilingual(n, rw, en, fr):
    return {
        "page": n,
        "columns": [
            {"language": language, "x0": 0, "x1": 1, "lines": [{"text": t} for t in texts]}
            for language, texts in (("rw", rw), ("en", en), ("fr", fr))
        ],
    }


_ANNEX_SIGNATURES = (
    [
        "(sé)",
        "MAKUZA Bernard",
        "Minisitiri w’Intebe",
        "Bibonywe kandi bishyizweho Ikirango cya",
        "Repubulika:",
    ],
    ["(sé)", "MAKUZA Bernard", "Prime Minister", "Seen and sealed with the Seal of the", "Republic:"],
    ["(sé)", "MAKUZA Bernard", "Premier Ministre", "Vu et scellé du Sceau de la République :"],
)


def test_the_next_order_whose_heading_is_broken_over_two_lines_is_no_annex_signatures_page():
    # Gazette n° 15 of 12/04/2010, pages 35-38: an annex, its signatures page, then the next Prime Minister's
    # order, its kind on one line and its number on the next, the office's words in its heading. Before
    # 2026-12-05 the order's first pages went into the annex, its opening was lost in every language, and
    # the annex after it was given to the order before.
    split = [
        _trilingual(
            35,
            [
                "UMUGEREKA KU ITEKA RYA MINISITIRI",
                "W’INTEBE N 0 14/03 RYO KUWA 03/03/2010",
                "Bibonywe kugira ngo byomekwe ku iteka rya",
            ],
            [
                "ANNEX TO THE PRIME MINISTER'S",
                "ORDER N 0 14/03 OF 03/03/2010",
                "Seen to be annexed to the Prime Minister's",
            ],
            [
                "ANNEXE A L’ARRETE DU PREMIER",
                "MINISTRE N 0 14/03 DU 03/03/2010",
                "Vu pour être annexé à l‟Arrêté du Premier",
            ],
        ),
        _trilingual(36, *_ANNEX_SIGNATURES),
        _trilingual(
            37,
            [
                "ITEKA RYA MINISITIRI W’INTEBE",
                "Nº18/03 RYO KUWA 08/4/2010",
                "RISHYIRAHO IMITERERE",
                "ISHAKIRO",
            ],
            [
                "PRIME MINISTER’S ORDER",
                "Nº18/03 OF 08/4/2010 DETERMINING THE",
                "STRUCTURE",
                "TABLE OF CONTENTS",
            ],
            [
                "ARRETE DU PREMIER MINISTRE",
                "Nº18/03 DU 08/4/2010 DETERMINANT LA",
                "STRUCTURE",
                "TABLE DES MATIERES",
            ],
        ),
        _trilingual(
            38,
            ["ITEKA RYA MINISITIRI W’INTEBE", "Nº18/03 RYO KUWA 08/4/2010", "Minisitiri w’Intebe,"],
            ["PRIME MINISTER’S ORDER", "Nº18/03 OF 08/4/2010 DETERMINING THE", "The Prime Minister,"],
            ["ARRETE DU PREMIER MINISTRE", "Nº18/03 DU 08/4/2010 DETERMINANT LA", "Le Premier Ministre,"],
        ),
    ]
    assert RG.annex_pages(split) == {35: 1, 36: 1}
    assert not RG.signatures_page(split[2]) and not RG.signatures_page(split[3])


def test_an_order_body_naming_the_prime_minister_after_an_annex_is_not_its_signatures():
    # The heading at the head of the page is read (as before), but a page of text that only names the
    # office ("The Prime Minister;") is not a signatures page either, wherever its heading is.
    split = [
        _trilingual(10, ["UMUGEREKA W’ITEKA"], ["ANNEX TO ORDER N° 5/03"], ["ANNEXE À L’ARRÊTÉ"]),
        _trilingual(
            11,
            ["Bibonywe kugira ngo bishyirwe ku mugereka"],
            ["Seen to be annexed to Prime Minister’s Order nº 5/03"],
            ["Vu pour être annexé à l’Arrêté"],
        ),
        _trilingual(
            12,
            ["Official Gazette nº 6 of 07/02/2024", "Minisitiri w’Intebe;", "Ashingiye ku Itegeko Nshinga"],
            ["Official Gazette nº 6 of 07/02/2024", "The Prime Minister;", "Pursuant to the Constitution"],
            ["Official Gazette nº 6 of 07/02/2024", "Le Premier Ministre;", "Vu la Constitution"],
        ),
    ]
    assert RG.annex_pages(split) == {10: 1, 11: 1}


def test_two_signatures_pages_after_an_annex_both_stay_with_it_and_then_it_ends():
    split = [
        _trilingual(20, ["UMUGEREKA W’ITEKA"], ["ANNEX TO ORDER N° 5/03"], ["ANNEXE À L’ARRÊTÉ"]),
        _trilingual(
            21, ["Bibonywe kugira ngo bishyirwe ku mugereka"], ["Seen to be annexed"], ["Vu pour être annexé"]
        ),
        {
            "page": 22,
            "columns": [
                {
                    "language": "fr",
                    "lines": [
                        {"text": t}
                        for t in (
                            "Kigali, 07/02/2024",
                            "(sé)",
                            "Dr NGIRENTE Edouard",
                            "Minisitiri w’Intebe",
                            "Prime Minister",
                            "Premier Ministre",
                            "(sé)",
                            "Assoc. Prof. BAYISENGE Jeannette",
                            "Minister of Public Service and Labour",
                        )
                    ],
                }
            ],
        },
        _trilingual(23, *_ANNEX_SIGNATURES),
        _trilingual(
            24,
            ["Ingingo ya mbere: Icyo iri teka rigamije"],
            ["Article One: Purpose"],
            ["Article premier: Objet"],
        ),
    ]
    assert RG.annex_pages(split) == {20: 1, 21: 1, 22: 1, 23: 1}


def test_a_french_heading_printing_arrete_with_an_inverted_breve_opens_its_instrument():
    # Gazette of 28/06/2019 prints "ARRȆTÉ" (U+0206): before 2026-12-05 the French of Arrêté présidentiel
    # nº 076/01 was not found and the French of nº 075/01 ran on over it.
    lines = [
        {"text": t, "page": 112}
        for t in (
            "ARRȆTÉ PRÉSIDENTIEL Nº 076/01 DU",
            "25/06/2019 RATIFIANT LE PROTOCOLE",
            "D’ACCORD",
            "Le Président;",
        )
    ]
    found = RG.openings(lines, "fr")
    assert [(f["kind"], f["number"], f["date"]) for f in found] == [
        ("presidential_order", "076/01", "2019-06-25")
    ]
    assert found[0]["title"].startswith("ARRȆTÉ PRÉSIDENTIEL")  # the title as printed


def test_an_annex_in_one_column_gets_no_version_made_of_its_signatures_page_alone():
    # Gazette of 31/07/2011, pages 23-25: Presidential Order nº 42/01's annex printed in one column in its three
    # languages, then the signatures in three columns. Its other languages hold that page alone: no versions.
    split = [
        {
            "page": 23,
            "columns": [
                {
                    "language": "fr",
                    "x0": 0,
                    "x1": 1,
                    "lines": [{"text": "ANNEXE A L’ARRETE PRESIDENTIEL Nº 42/01"}],
                }
            ],
        },
        {
            "page": 24,
            "columns": [
                {
                    "language": "fr",
                    "x0": 0,
                    "x1": 1,
                    "lines": [{"text": "Seen to be annexed to the Presidential Order nº 42/01"}],
                }
            ],
        },
        _trilingual(
            25,
            ["Kigali, kuwa 06/06/2011", "(sé)", "KAGAME Paul", "Perezida wa Repubulika"],
            ["Kigali, on 06/06/2011", "(sé)", "KAGAME Paul", "President of the Republic"],
            ["Kigali, le 06/06/2011", "(sé)", "KAGAME Paul", "Président de la République"],
        ),
    ]
    roles = RG.annex_pages(split)
    assert roles == {23: 1, 24: 1, 25: 1}
    (annex,) = RG.annexes(split, roles)
    assert list(annex["versions"]) == ["fr"] and annex["pages"] == [23, 24, 25]
    assert annex["versions"]["fr"][-1]["text"] == "Président de la République"  # its own signatures stay


def _two_language_pages() -> tuple[list[dict], dict]:
    """The last two pages of a law printed in French and Kinyarwanda side by side: our OCR's words and
    places, and Document AI's reading of the last. The words are invented; places and lengths are real."""
    import json
    from pathlib import Path

    fixture = json.loads(
        (Path(__file__).parent / "fixtures" / "rw" / "two-language-last-page.json").read_text()
    )
    return fixture["pages"], fixture["docai_page_13"]


def _words(column: dict) -> int:
    return sum(len(line["text"].split()) for line in column["lines"])


def test_a_two_language_page_whose_signatures_cross_the_gutter_is_read_by_the_page_before_s_columns():
    pages, _ = _two_language_pages()
    page = RG.split_page(pages[1], 2, "rw")
    assert page["layout"] == "single"  # the signatures centred across it hide its gutter
    before, last = RG.split_issue(pages)
    assert [c["language"] for c in before["columns"]] == ["fr", "rw"]
    assert last["layout"] == "2_columns"
    assert [c["language"] for c in last["columns"]] == ["fr", "rw"]
    french, kinyarwanda = (" ".join(line["text"] for line in c["lines"]) for c in last["columns"])
    assert "Art. 51." in french and "Ingingo ya 51" not in french
    assert "Ingingo ya 51" in kinyarwanda and "Art. 51." not in kinyarwanda
    assert _words(last["columns"][0]) + _words(last["columns"][1]) == _words(
        page["columns"][0]
    )  # no word lost
    streams = RG.streams([before, last])
    assert {line["page"] for line in streams["rw"]} == {1, 2}  # the Kinyarwanda version reaches its last page


def test_a_page_in_one_language_is_not_split_by_the_columns_of_two_languages_beside_it():
    pages, _ = _two_language_pages()
    # The law's last page as printed, its Kinyarwanda column's words put in French: the page before's
    # gutter holds on it, and only the languages its columns read as keep it whole.
    spans = [(c["x0"], c["x1"]) for c in RG.split_page(pages[0], 1)["columns"]]
    gutter = (spans[0][1] + spans[1][0]) / 2
    french = "La présente loi est applicable à toutes les sociétés coopératives de la République".split()
    french_only = {
        **pages[1],
        "words": [
            {**w, "text": french[k % len(french)]} if w["xmin"] > gutter else w
            for k, w in enumerate(pages[1]["words"])
        ],
    }
    words = french_only["words"]
    assert RG.held_gutters(words, RG.fitted_gutters(words, spans))
    out = RG.split_issue([pages[0], french_only])
    assert out[1]["layout"] == "single"


def test_a_page_s_own_gutter_is_used_where_it_lies_apart_from_the_page_before_s():
    pages, _ = _two_language_pages()
    # Facing pages' margins differ: the last page set 45 pt further right than the page before.
    as_printed = RG.split_issue(pages)[1]
    moved = {
        **pages[1],
        "words": [{**w, "xmin": w["xmin"] + 45, "xmax": w["xmax"] + 45} for w in pages[1]["words"]],
    }
    last = RG.split_issue([pages[0], moved])[1]
    assert [c["language"] for c in last["columns"]] == ["fr", "rw"]
    # Every word stays in its own language's column (taken where the page before's gutter lies, the
    # first Kinyarwanda words of the lines went to the French column).
    assert [_words(c) for c in last["columns"]] == [_words(c) for c in as_printed["columns"]]


def _two_language_first_page() -> tuple[dict, dict]:
    """The first page of the same law, which Document AI read as a table of two columns."""
    import json
    from pathlib import Path

    fixture = json.loads(
        (Path(__file__).parent / "fixtures" / "rw" / "two-language-first-page.json").read_text()
    )
    return fixture["page"], fixture["docai_page_1"]


def test_a_two_language_page_read_as_a_table_takes_its_cells_column_by_column():
    first, docai = _two_language_first_page()
    split = RG.split_page(first, 1)
    assert split["layout"] == "2_columns" and [c["language"] for c in split["columns"]] == ["fr", "rw"]
    fixed = RG.correct_page(split, docai)
    assert fixed["read_by"] == "docai"
    for old, new in zip(split["columns"], fixed["columns"], strict=True):
        assert _words(new) >= 0.8 * _words(old)
        # The second reading reached the column (before 2026-12-11 a table's cells were left out and
        # both columns kept our OCR's words unflagged).
        assert any(line.get("read_by") == "docai" for line in new["lines"])
    french, kinyarwanda = (" ".join(line["text"] for line in c["lines"]) for c in fixed["columns"])
    assert "Article premier." in french and "Ingingo" not in french
    assert "Ingingo ya mbere." in kinyarwanda and "Article" not in kinyarwanda


def test_a_column_the_second_reading_leaves_bare_keeps_our_ocr_and_is_not_counted_as_read_twice():
    pages, _ = _two_language_pages()
    last = RG.split_issue(pages)[1]
    fixed = RG.correct_page(last, {"nodes": []})
    # rwanda.py counts only "docai" pages as read twice; this page keeps its one_reading flag.
    assert fixed["read_by"] == "docai_part"
    # The column that would have lost its words keeps our OCR's lines as they were.
    assert any(
        new["lines"] == old["lines"] for new, old in zip(fixed["columns"], last["columns"], strict=True)
    )


def test_a_word_our_ocr_misread_does_not_carry_the_words_after_it_into_the_other_column():
    french = ["Loi du 18 avril 198O re1ative aux sociétés coopératives.", "Article premier."]
    kinyarwanda = ["Itegeko ryo ku wa 18 Mata 1980 ryerekeye amakoperative.", "Ingingo ya mbere."]
    split = RG.split_page(page(french, kinyarwanda), 1, spans=COLUMNS[:2])
    columns = [
        {**c, "language": language} for c, language in zip(split["columns"], ["fr", "rw"], strict=True)
    ]
    reading = {
        "nodes": [
            {"kind": "paragraph", "text": "Loi du 18 avril 1980 relative aux sociétés coopératives."},
            {"kind": "heading", "text": "Article premier."},
            {"kind": "paragraph", "text": "Itegeko ryo ku wa 18 Mata 1980 ryerekeye amakoperative."},
            {"kind": "heading", "text": "Ingingo ya mbere."},
        ]
    }
    fixed, every = RG._correct_by_column(columns, reading)
    assert every
    texts = [" ".join(line["text"] for line in c["lines"]) for c in fixed]
    # "1980", held by the Kinyarwanda column alone, and "relative", held by neither, stay French.
    assert "1980 relative aux" in texts[0]
    assert "relative" not in texts[1] and texts[1].count("1980") == 1


def test_a_two_language_scan_takes_document_ai_s_words_column_by_column_and_loses_none():
    pages, docai = _two_language_pages()
    last = RG.split_issue(pages)[1]
    fixed = RG.correct_page(last, docai)
    assert fixed["read_by"] == "docai"
    # Document AI read this page heading by heading across the languages and left out the Kinyarwanda
    # paragraphs: neither column loses words, and none of one language's words is taken into the other.
    for old, new in zip(last["columns"], fixed["columns"], strict=True):
        assert _words(new) >= 0.8 * _words(old)
    french, kinyarwanda = (" ".join(line["text"] for line in c["lines"]) for c in fixed["columns"])
    assert "Ingingo" not in french and "Art. 51." not in kinyarwanda
    # Read as the one text it is, as before, the columns' words move from one language to the other.
    old = RG.correct_lines(
        [line for c in last["columns"] for line in c["lines"]],
        " ".join(
            " ".join(filter(None, [n.get("marker"), n.get("text")]))
            for n in docai["nodes"]
            if n.get("kind") != "furniture"
        ),
    )
    old_french = " ".join(line["text"] for line in old[: len(last["columns"][0]["lines"])])
    old_kinyarwanda = " ".join(line["text"] for line in old[len(last["columns"][0]["lines"]) :])
    assert "Ingingo" in old_french or "Art. 51." in old_kinyarwanda


def test_a_paragraph_read_across_both_languages_starts_in_the_language_it_opens_with():
    french = ["Article 18.", "Les dispositions de la présente loi."]
    kinyarwanda = ["Ingingo ya 18.", "Ibiteganywa n'iri tegeko."]
    split = RG.split_page(page(french, kinyarwanda), 1, spans=COLUMNS[:2])
    columns = [
        {**c, "language": language} for c, language in zip(split["columns"], ["fr", "rw"], strict=True)
    ]
    # Document AI read both headings and the French paragraph as one (rw-law-08-90-1990 page 7).
    reading = {
        "nodes": [
            {"kind": "paragraph", "text": "Article 18. Ingingo ya 18. Les dispositions de la présente loi."},
            {"kind": "paragraph", "text": "Ibiteganywa n'iri tegeko."},
        ]
    }
    fixed, _ = RG._correct_by_column(columns, reading)
    texts = [" ".join(line["text"] for line in c["lines"]) for c in fixed]
    assert "Article 18." in texts[0] and "Article" not in texts[1]
    assert "Ingingo ya 18." in texts[1] and "Ingingo" not in texts[0]


def test_a_table_cell_no_column_s_words_decide_goes_to_the_column_of_its_place_in_the_row():
    french = ["Section I.", "Dispositions générales."]
    kinyarwanda = ["Igice cya I.", "Amategeko rusange."]
    split = RG.split_page(page(french, kinyarwanda), 1, spans=COLUMNS[:2])
    columns = [
        {**c, "language": language} for c, language in zip(split["columns"], ["fr", "rw"], strict=True)
    ]
    row = lambda *cells: [{"text": text} for text in cells]  # noqa: E731
    # Two signatories' names neither column's OCR read, in no language: the row's places decide (before
    # 2026-12-12 each went where the cell before had ended, both to the Kinyarwanda column).
    reading = {
        "nodes": [
            {
                "kind": "table",
                "header_rows": [],
                "body_rows": [
                    row("Section I.", "Igice cya I."),
                    row("Dispositions générales.", "Amategeko rusange."),
                    row("NSANZIMANA Sylvestre.", "HABYARIMANA Juvénal."),
                ],
            }
        ]
    }
    fixed, _ = RG._correct_by_column(columns, reading)
    texts = [" ".join(line["text"] for line in c["lines"]) for c in fixed]
    assert "NSANZIMANA" in texts[0] and "NSANZIMANA" not in texts[1]
    assert "HABYARIMANA" in texts[1] and "HABYARIMANA" not in texts[0]


def test_a_cover_s_titles_printed_across_the_gutter_are_kept_whole_in_their_own_language():
    pages, _ = _two_language_pages()
    body = [w for w in pages[1]["words"] if w["ymin"] < 300]
    spans = RG.fitted_gutters(body, [(c["x0"], c["x1"]) for c in RG.split_page(pages[0], 1)["columns"]])
    gutter = (spans[0][1] + spans[1][0]) / 2

    def title(text: str, y: float) -> list[dict]:
        words, x = [], gutter - 6.5 * len(text) / 2
        for word in text.split():
            words.append({"xmin": x, "ymin": y, "xmax": x + 13 * len(word), "ymax": y + 26, "text": word})
            x += 13 * len(word) + 10
        return words

    cover = {
        **pages[1],
        "words": body
        + title("CONSTITUTION DE LA REPUBLIQUE RWANDAISE", 380)
        + title("ITEGEKO NSHINGA RYA REPUBULIKA Y'U RWANDA", 440),
    }
    split = RG._whole_lines_across(cover, 2, None, None, spans, ["fr", "rw"])
    french, kinyarwanda = (
        [line["text"] for line in c["lines"] if line.get("across")] for c in split["columns"]
    )
    assert french == ["CONSTITUTION DE LA REPUBLIQUE RWANDAISE"]
    assert kinyarwanda == ["ITEGEKO NSHINGA RYA REPUBULIKA Y'U RWANDA"]


def test_a_number_printed_with_a_leading_nought_in_one_language_only_is_one_instrument():
    # rw-law-06-1988: the Kinyarwanda title prints "06/1988", the French "6/1988".
    pages = [
        {
            **p,
            "words": [
                {**w, "text": "9/2026"} if w["xmin"] >= COLUMNS[2][0] and w["text"] == "009/2026" else w
                for w in p["words"]
            ],
        }
        for p in law(RW, EN, FR)
    ]
    found = RG.instruments(RG.streams(RG.split_issue(pages)))
    assert len(found) == 1
    assert sorted(found[0]["versions"]) == ["en", "fr", "rw"]


def test_a_number_both_columns_hold_does_not_carry_a_title_into_the_other_column():
    french = ["ARRETE PRESIDENTIEL No 32/01 DU 4 MAI 1995", "Le Président de la République,"]
    kinyarwanda = ["ITEKA RYA PEREZIDA N 32/01 RYO KU WA 4 GICURASI 1995", "Perezida wa Repubulika,"]
    split = RG.split_page(page(french, kinyarwanda), 1, spans=COLUMNS[:2])
    columns = [
        {**c, "language": language} for c, language in zip(split["columns"], ["fr", "rw"], strict=True)
    ]
    # Document AI read "N°" (our OCR: "No" in French, "N" in Kinyarwanda); both columns hold "32/01".
    reading = {
        "nodes": [
            {"kind": "heading", "text": "ARRETE PRESIDENTIEL No 32/01 DU 4 MAI 1995"},
            {"kind": "heading", "text": "ITEKA RYA PEREZIDA No 32/01 RYO KU WA 4 GICURASI 1995"},
            {"kind": "paragraph", "text": "Le Président de la République,"},
            {"kind": "paragraph", "text": "Perezida wa Repubulika,"},
        ]
    }
    fixed, _ = RG._correct_by_column(columns, reading)
    texts = [" ".join(line["text"] for line in c["lines"]) for c in fixed]
    assert "32/01 RYO" in texts[1]  # rw-presidential-order-32-01-1995 keeps its number
    assert texts[0].count("32/01") == 1


def test_two_titles_printed_side_by_side_in_large_type_stay_in_their_own_columns():
    pages, _ = _two_language_pages()
    body = [w for w in pages[1]["words"] if w["ymin"] < 300]
    spans = RG.fitted_gutters(body, [(c["x0"], c["x1"]) for c in RG.split_page(pages[0], 1)["columns"]])
    gutter = (spans[0][1] + spans[1][0]) / 2

    def words(text: str, x: float, y: float) -> list[dict]:
        out = []
        for word in text.split():
            out.append({"xmin": x, "ymin": y, "xmax": x + 11 * len(word), "ymax": y + 26, "text": word})
            x += 11 * len(word) + 9
        return out

    french = "DÉCRET-LOI DU 9 JUILLET 1975 PORTANT"
    kinyarwanda = "ITEGEKO-TEKA RYO KUWA 9 NYAKANGA 1975 RISHYIRAHO"
    # decree-law 39/75: each column's title in large type, the gap between them a word space.
    row = words(french, gutter - 20 * len(french) / 2 - 6, 380)
    row += words(kinyarwanda, max(w["xmax"] for w in row) + 12, 380)
    split = RG._whole_lines_across({**pages[1], "words": body + row}, 2, None, None, spans, ["fr", "rw"])
    texts = [" ".join(line["text"] for line in c["lines"]) for c in split["columns"]]
    assert "NYAKANGA" in texts[1] and "NYAKANGA" not in texts[0]
    assert "JUILLET" in texts[0] and "JUILLET" not in texts[1]


def test_a_law_and_an_order_whose_numbers_differ_by_a_leading_nought_stay_two_instruments():
    pages = []
    for p in law(RW, EN, FR):
        english = [COLUMNS[1][0] <= w["xmin"] < COLUMNS[2][0] for w in p["words"]]
        pages.append(
            {
                **p,
                "words": [
                    {
                        **w,
                        "text": {"LAW": "MINISTERIAL ORDER", "009/2026": "9/2026"}.get(w["text"], w["text"]),
                    }
                    if en
                    else w
                    for w, en in zip(p["words"], english, strict=True)
                ],
            }
        )
    found = RG.instruments(RG.streams(RG.split_issue(pages)))
    assert [(e["kind"], sorted(e["versions"])) for e in found] == [
        ("law", ["fr", "rw"]),
        ("ministerial_order", ["en"]),
    ]


def test_a_page_s_own_gutter_is_found_where_it_lies_beyond_the_reach_of_the_borrowed_one():
    pages, _ = _two_language_pages()
    as_printed = RG.split_issue(pages)[1]
    # rw-law-1963-ac8d1f43 page 8: its gutter some 135 pt from its neighbour's.
    moved = {
        **pages[1],
        "words": [{**w, "xmin": w["xmin"] + 100, "xmax": w["xmax"] + 100} for w in pages[1]["words"]],
    }
    last = RG.split_issue([pages[0], moved])[1]
    assert [c["language"] for c in last["columns"]] == ["fr", "rw"]
    assert RG.side_by_side(last)  # about as wide as each other, so read column by column (correct_page)
    # Every word in its own language's column (the gutter's printed rule "|" aside).
    words = lambda split: [  # noqa: E731
        sorted(w for line in c["lines"] for w in line["text"].split() if w != "|") for c in split["columns"]
    ]
    assert words(last) == words(as_printed)


def test_names_centred_across_the_gutter_do_not_hide_a_page_s_own_gutter():
    # rw-law-1991-9836a012 page 7: six rows of text either side of a gutter at 410 pt, then the
    # signatories' names, each centred across it.
    def word(text, x0, x1, y):
        return {"text": text, "xmin": x0, "xmax": x1, "ymin": y, "ymax": y + 10}

    words = []
    for n in range(6):
        y = 100 + 20 * n
        words += [word("La", 60, 80, y), word("présente", 85, 140, y), word("loi", 145, 380, y)]
        words += [word("Iri", 440, 460, y), word("tegeko", 465, 510, y), word("rizatangira", 515, 760, y)]
    for n, (first, last) in enumerate((("HABYARIMANA", "Juvénal,"), ("NSANZIMANA", "Sylvestre."))):
        y = 260 + 40 * n
        words += [word(first, 360, 460, y), word(last, 465, 520, y), word("(sé)", 400, 420, y + 15)]
    own = RG._own_gutter(words, 1000)
    assert own is not None and 380 < own[0] < 440


def test_regulations_and_the_instructions_naming_them_are_one_instrument_across_a_leading_nought():
    # Kinyarwanda's "AMABWIRIZA" (regulations) n° 06/2010, its English "INSTRUCTIONS" n° 6/2010: one
    # instrument, as where both print 06/2010 (fourth review, 2026-12-12); a Law and an Order stay two.
    def keys(first: tuple[str, str], second: tuple[str, str]) -> list[list[str]]:
        by_number: dict[str, dict] = {}
        for language, (kind, number) in zip(("rw", "en"), (first, second), strict=True):
            key = RG._key(by_number, {"number": number, "kind": kind, "date": None}, language)
            by_number.setdefault(key, {"number": number, "kind": kind, "date": None, "versions": {}})
            by_number[key]["versions"][language] = {"kind": kind}
        return [sorted(entry["versions"]) for entry in by_number.values()]

    assert keys(("regulations", "06/2010"), ("instructions", "6/2010")) == [["en", "rw"]]
    assert keys(("regulations", "01/2012"), ("practice_direction", "1/2012")) == [["en", "rw"]]
    assert keys(("law", "009/2026"), ("ministerial_order", "9/2026")) == [["rw"], ["en"]]


def _columns_holding(french: str, kinyarwanda: str) -> tuple[list[dict], list[set[str]]]:
    columns = [{"language": "fr"}, {"language": "rw"}]
    return columns, [{RG._fold(w) for w in text.split()} - {""} for text in (french, kinyarwanda)]


def test_an_article_heading_both_columns_number_alike_moves_a_paragraph_into_its_own_language():
    # Document AI: "… n'iri tegeko. Article 19. La présente loi …" read as one paragraph; both columns
    # hold "19", French alone "Article".
    columns, held = _columns_holding(
        "Article 19. La présente loi entre en vigueur.",
        "Ingingo ya 19. Iri tegeko ritangira gukurikizwa.",
    )
    words = "Iri tegeko ritangira gukurikizwa. Article 19. La présente loi entre en vigueur.".split()
    parts: list[list[str]] = [[], []]
    assert RG._place(words, columns, held, parts) == 0
    assert parts == [words[4:], words[:4]]


def test_a_number_one_column_misread_does_not_move_a_paragraph_on_a_number_both_hold():
    # The Kinyarwanda column's OCR read "32/0l"; both columns hold "1995". A number, however long, moves
    # nothing: the order keeps its number (2026-12-12 review, rw-presidential-order-32-01-1995).
    columns, held = _columns_holding(
        "ARRETE PRESIDENTIEL No 32/01 DU 4 MAI 1995", "ITEKA RYA PEREZIDA N 32/0l RYO 1995"
    )
    words = "ITEKA RYA PEREZIDA N 32/01 1995 RYO".split()
    parts: list[list[str]] = [[], []]
    assert RG._place(words, columns, held, parts) == 1
    assert parts == [[], words]


def _row(x_spans: list[tuple[float, float]], y: float) -> list[dict]:
    return [{"text": "mot", "xmin": a, "xmax": b, "ymin": y, "ymax": y + 10} for a, b in x_spans]


def test_a_gutter_some_rows_share_is_found_only_where_enough_of_them_do():
    # Ten rows of three words; `shared` have their widest gap at the gutter (380-440), the rest only a
    # narrow one there and their widest gap each somewhere else (a list of names: no gutter to speak of).
    def page(shared: int) -> list[dict]:
        words = []
        for n in range(10):
            y = 120 + 20 * n
            if n < shared:
                words += _row([(60, 380), (440, 700), (705, 760)], y)
            else:
                g = 240 + 12 * n  # its widest gap (30 pt) left of the gutter, crossed by the other rows
                words += _row([(60, g), (g + 30, 395), (405, 760)], y)
        return words

    assert RG._own_gutter(page(2), 1000) is None  # two rows in ten: under two in five
    own = RG._own_gutter(page(5), 1000)  # half of them: enough, though not most
    assert own is not None and 395 < own[0] < 405


def test_a_gutter_crossed_by_many_rows_words_loses_to_one_fewer_rows_share_clear():
    # Eight rows with their widest gap at 250-270 (a short first word), crossed by six rows of text whose
    # widest gap is the gutter (380-440), where the eight have a narrow gap too: the gutter wins.
    words = []
    for n in range(6):
        words += _row([(60, 80), (85, 140), (145, 380), (440, 460), (465, 760)], 120 + 20 * n)
    for n in range(8):
        words += _row([(60, 250), (270, 405), (415, 760)], 240 + 20 * n)
    own = RG._own_gutter(words, 1000)
    assert own is not None and 405 <= own[0] <= 415


def test_many_names_centred_across_the_gutter_do_not_make_a_gutter_of_their_own():
    # Three rows of text either side of the gutter (380-440), then six signatories, each a first and a
    # last name centred across it: their two-word rows are left out of the count.
    words = []
    for n in range(3):
        words += _row([(60, 80), (85, 140), (145, 380), (440, 460), (465, 510), (515, 760)], 120 + 20 * n)
    for n in range(6):
        words += _row([(360, 460), (465, 520)], 200 + 40 * n)
    own = RG._own_gutter(words, 1000)
    assert own is not None and 380 < own[0] < 440


def test_a_page_s_own_gutter_no_plainer_than_the_borrowed_one_leaves_the_borrowed_one():
    # The 1966 law's last page: its own gutter (405 pt) and the one fitted from the page before (412 pt)
    # each have 27 rows' gaps over them, no word across; the fitted one is kept as it is.
    pages, _ = _two_language_pages()
    before, last = RG.split_issue(pages)
    fitted = RG.fitted_gutters(pages[1]["words"], [(c["x0"], c["x1"]) for c in before["columns"]])
    own = RG._own_gutter(pages[1]["words"], pages[1]["height"])
    assert own[1] == own[2]((fitted[0][1] + fitted[1][0]) / 2) and own[0] != (fitted[0][1] + fitted[1][0]) / 2
    assert [(c["x0"], c["x1"]) for c in last["columns"]] == fitted


def _table(words, *rows):
    xs, ys = [w["xmin"] for w in words], [w["ymin"] for w in words]
    cells = [[{"text": text, "row_span": 1, "col_span": 1} for text in row] for row in rows]
    box = (min(xs), min(ys), max(w["xmax"] for w in words), max(w["ymax"] for w in words))
    return {"header_rows": cells[:1], "body_rows": cells[1:], "words": words, "box": box}


def test_a_page_held_whole_by_a_table_keeps_its_table_and_the_language_of_its_text():
    # Before 2026-12-17 such a page had no column and its table reached no document. Its language is the text's
    # unless its cells clearly say another: a budget names its programmes in both.
    page = _two_columns(["Programme of the Ministry 12"], ["Gahunda ya Minisiteri 14"])
    table = _table(
        page["words"],
        ["Gahunda ya Minisiteri ya Leta mu gihugu", "12"],
        ["The fees of the Ministry and the State", "14"],
    )
    split = RG.split_page(page, 337, carried="en", tables=[table])
    assert split["layout"] == "single"
    assert [bool(line.get("table")) for line in split["columns"][0]["lines"]].count(True) == 1
    assert split["columns"][0]["language"] == "en"
    plain = _table(
        page["words"], ["Article of the law", "12"], ["The fees of the Ministry and the State", "14"]
    )
    assert RG.split_page(page, 337, carried="fr", tables=[plain])["columns"][0]["language"] == "en"


def test_a_lost_page_is_flagged_on_the_last_unit_before_it_in_each_document_it_belongs_to():
    nodes = [{"page": 4, "text": "a"}, {"page": 6, "text": "b"}, {"page": 9, "text": "c"}]
    RG.flag_lost_pages(nodes, [4, 9], {2: 80, 7: 91, 10: 40, 11: 12, 14: 5})
    flagged = [[f["primary"] for f in n.get("flags", [])] for n in nodes]
    assert flagged == [
        [],
        ["Page 7: 91 printed words are in no document"],
        ["Page 10: 40 printed words are in no document", "Page 11: 12 printed words are in no document"],
    ]
    assert nodes[1]["flags"][0]["severity"] == "high" and nodes[1]["flags"][0]["kind"] == "page_lost"


def test_an_annex_keeps_the_language_printed_in_it_as_a_table_alone():
    # Prime Minister's Order 63/03 of 2015, annex 3: headed in Kinyarwanda and French, its salary table in
    # English, then the page that says it is annexed. The English, a table and no line of text, was dropped.
    def page(number, **columns):
        return {
            "page": number,
            "columns": [
                {"language": language, "x0": 0, "x1": 100, "lines": lines}
                for language, lines in columns.items()
            ],
        }

    def lines(text):
        return [{"text": text, "x0": 0, "y0": 0, "x1": 100, "y1": 10}]

    cells = {"header_rows": [[{"text": "Post"}]], "body_rows": [[{"text": "Director General"}]]}
    split = [
        page(1, rw=lines("UMUGEREKA WA III"), fr=lines("ANNEXE III")),
        page(2, en=[{**lines("")[0], "table": cells}]),
        page(
            3,
            rw=lines("Bibonywe kugira ngo byomekwe ku Iteka"),
            fr=lines("Vu pour être annexé à l’Arrêté"),
        ),
        page(4, rw=lines("Kigali"), fr=lines("Kigali")),
    ]
    (annex,) = RG.annexes(split, {1: 1, 2: 1, 3: 1, 4: 1})
    assert [line["page"] for line in annex["versions"]["en"]] == [2]


def _printed_table(*rows):
    return {
        "text": "",
        "table": {"header_rows": [], "body_rows": [[{"text": c} for c in row] for row in rows]},
    }


def test_words_only_the_second_reading_has_are_not_lost_beside_a_table():
    """Before, after or inside a table, on the line of text beside it or noted on the table."""
    table = {**_printed_table(["Visa", "50"], ["Permit", "70"]), "page": 1, "y0": 30, "y1": 60}
    lines = [
        {"text": "The fees are set out below", "page": 1, "y0": 10, "y1": 20},
        table,
        {"text": "This order comes into force", "page": 1, "y0": 80, "y1": 90},
    ]
    before = RG.correct_lines(
        lines, "The fees are set out below as follows Visa 50 Permit 70 This order comes into force"
    )
    assert before[0]["text"] == "The fees are set out below as follows"
    assert before[1] == table and before[2]["text"] == "This order comes into force"

    last = RG.correct_lines(lines[:2], "The fees are set out below Visa 50 Permit 70 Done at Kigali")
    assert "Done at Kigali" in last[0]["text"]  # no line follows the table: the nearest, and flagged
    assert any("Done at Kigali" in new for new, _, _ in last[0]["differences"])

    inside = RG.correct_lines(
        lines, "The fees are set out below Visa 50 Passport 60 Permit 70 This order comes into force"
    )
    assert inside[1]["table"] == table["table"]  # the cells stay as read
    assert inside[1]["differences"] == [("", "Passport 60", "Layout Parser")]
    [node] = [n for n in RG.structure(inside, "en", part="body") if n["kind"] == "table"]
    assert node["differences"] == inside[1]["differences"]  # and reach the reviewer's flags


def test_a_page_read_in_another_order_keeps_one_copy_of_its_words():
    """The OCR read a line in another order and was unsure of one word: its run is dropped, so the
    second reading's copy stays. Where it was sure of every word, its own run stays and no copy is added."""
    words = "minister council party member session budget"
    backwards = " ".join(reversed(words.split()))
    better = f"Article one {words}"
    unsure = [{"text": backwards, "doubtful": {"party"}}, {"text": "Article one", "doubtful": set()}]
    kept = " ".join(line["text"] for line in RG.correct_lines(unsure, better)).split()
    assert sorted(kept) == sorted(better.split())
    sure = [{"text": backwards, "doubtful": set()}, {"text": "Article one", "doubtful": set()}]
    kept = " ".join(line["text"] for line in RG.correct_lines(sure, better)).split()
    assert sorted(kept) == sorted(better.split())


# --- an instrument's title at the foot of a page of another language, or of none (title_at_foot) ---------


def _sheet(lines: list[str]) -> dict:
    """A portrait page, its lines from the top but the last two, at its foot."""
    words = []
    for at, line in enumerate(lines):
        x, y = 70.0, 60.0 + 14 * at if at < len(lines) - 2 else 740.0 + 14 * (at - len(lines) + 2)
        for word in line.split():
            words.append({"xmin": x, "ymin": y, "xmax": x + 5.0 * len(word), "ymax": y + 10, "text": word})
            x += 5.0 * len(word) + 4
    return {"width": 595.0, "height": 842.0, "words": words}


SUMMARY = [
    "Ibirimo/Summary/Sommaire",
    "N° 30/2005 ryo kuwa 23/12/2005",
    "Itegeko rigena imari ya Leta y’umwaka wa 2006................",
    "N° 30/2005 of 23/12/2005",
    "Law determining the state finances for the 2006 fiscal year.........",
    "N° 30/2005 du 23/12/2005",
    "Loi portant fixation des finances de l’Etat pour l’exercice 2006.......",
]
TITLE_RW = "ITEGEKO N° 30/2005 RYO KUWA 23/12/2005 RIGENA IMARI YA LETA Y’UMWAKA WA"
BODY_RW = ["Twebwe, EXAMPLE Name,", "Perezida wa Repubulika;", *[line for line in RW if line]]
BODY_EN = [
    "LAW N° 30/2005 OF 23/12/2005 DETERMINING THE STATE FINANCES",
    "We, EXAMPLE Name,",
    "President of the Republic;",
    *[line for line in EN if line],
]
BODY_FR = [
    "LOI N° 30/2005 DU 23/12/2005 PORTANT FIXATION DES FINANCES DE L’ETAT",
    "Nous, EXAMPLE Name,",
    "Président de la République ;",
    *[line for line in FR if line],
]


def _issue(*pages: list[str]) -> list[dict]:
    """Pages printed in one column each."""
    return RG.title_at_foot(
        [RG.split_page(_sheet(lines), n, spans=[(60.0, 535.0)]) for n, lines in enumerate(pages, 1)]
    )


def test_a_title_at_the_foot_of_the_front_page_opens_the_language_printed_first():
    """Official Gazette no Special bis of 31.12.2005: Law n° 30/2005 printed whole in Kinyarwanda, then in
    English, then in French. The Kinyarwanda title stands under the contents on page 1, and its text (pages 2
    to 8) was in no document."""
    split = _issue([*SUMMARY, TITLE_RW, "2006"], BODY_RW, BODY_EN, BODY_FR)
    assert [c["language"] for c in split[0]["columns"]] == [None, "rw"]
    [law_30] = RG.instruments(RG.streams(split))
    assert {k: v["pages"] for k, v in law_30["versions"].items()} == {
        "rw": [1, 2],
        "en": [3, 3],
        "fr": [4, 4],
    }
    assert law_30["versions"]["rw"]["title"] == f"{TITLE_RW} 2006"  # the year is not the page's number
    assert split[0]["furniture"] == []
    nodes = RG.structure(RG.streams(split)["rw"], "rw")
    assert RG.article_numbers(nodes) == ["1", "2"]
    assert not any("Sommaire" in node.get("text", "") for node in nodes)  # the contents stay outside it


def test_a_title_at_the_foot_of_another_languages_last_page_opens_there_too():
    split = _issue(BODY_EN, [*BODY_FR[3:], TITLE_RW], BODY_RW)
    assert [c["language"] for c in split[1]["columns"]] == ["fr", "rw"]
    assert RG.openings(RG.streams(split)["rw"], "rw")[0]["page"] == 2


def test_a_page_is_left_as_read_where_its_foot_does_not_surely_open_the_next_page():
    front = [*SUMMARY, TITLE_RW]

    def unchanged(*pages):
        return all(len(page["columns"]) == 1 for page in _issue(*pages))

    assert not unchanged(front, BODY_RW)
    # the next page prints the title itself, so the foot's is a contents entry
    assert unchanged(front, [TITLE_RW, *BODY_RW])
    # the title is printed over the text further on
    assert unchanged(front, BODY_RW, [TITLE_RW, *BODY_RW])
    # a contents line, with its dots
    assert unchanged([*SUMMARY, f"{TITLE_RW} 2006.........."], BODY_RW)
    # another language goes on under it
    assert unchanged([*front, "Loi portant fixation des finances de l’Etat pour les exercices"], BODY_RW)
    # the next page is in another language, or begins no text
    assert unchanged(front, BODY_FR[1:])
    assert unchanged(front, ["Iri tegeko rigena ikigo kandi mu Rwanda na ku", "ya kandi mu Rwanda"])


def test_a_figure_under_a_title_is_its_year_only_where_the_title_asks_for_one():
    assert RG._year_of_title("RIGENA IMARI YA LETA Y’UMWAKA WA", "2006")
    assert RG._year_of_title("DETERMINING THE STATE FINANCES FOR THE FISCAL YEAR", "2006")
    assert not RG._year_of_title("RIGENA IMARI YA LETA Y’UMWAKA WA", "20")  # a page's number
    assert not RG._year_of_title("GOVERNING EXAMPLES", "2006")


def test_a_currencys_code_keeps_its_capitals_beside_its_amount():
    for printed, cited in (
        ("LAW N° 1/2031 RELATING TO THE CREDIT (SDR 47,900,000)", "(SDR 47,900,000)"),
        ("LAW N° 1/2031 RELATING TO THE GRANT (USD4,045,000)", "(USD4,045,000)"),
        ("LOI N° 1/2031 RELATIF AU DON (68.900.000 DTS)", "(68.900.000 DTS)"),
        ("ITEGEKO N° 1/2031 RYEMERERA INGUZANYO N° 4674-RW", "4674-RW"),
    ):
        assert RG.cited_title(printed, {}, "en").endswith(cited)
    assert "ua" in RG.cited_title("ITEGEKO RYA UA MURI 2031", {}, "rw")  # beside no amount, no currency


def test_a_french_title_takes_the_accents_its_own_text_prints():
    nodes = paragraphs(
        "Après examen de l'Accord de prêt signé à Zorville, au Quelborn le 06 avril 2031, entre la République "
        "du Quelborn et la Banque a été relu.",
        "Il a signé à Zorville la lettre à la Banque.",
    )
    title = RG.cited_title(
        "LOI N° 26/2031 DU 30/06/2031 APPROUVANT L'ACCORD DE PRET SIGNE A ZORVILLE, ENTRE LA REPUBLIQUE DU "
        "QUELBORN ET LA BANQUE, COMPLETANT LE DECRET-LOI N° 20/75",
        RG.names_in(nodes, "fr"),
        "fr",
        nodes=nodes,
    )
    assert "prêt signé à Zorville, entre la République du Quelborn" in title
    assert "complétant le décret-loi n° 20/75" in title  # French writes them no other way


def test_a_word_that_could_be_two_is_left_where_the_text_does_not_say():
    nodes = paragraphs("La Banque a relu la lettre envoyée à la Commission.")
    assert RG.cited_title("LOI RELATIVE A UN POSTE", {}, "fr", nodes=nodes) == "Loi relative a un poste"
    # Without the text, only what French spells one way.
    assert RG.cited_title("LOI RELATIVE A LA SECURITE", {}, "fr") == "Loi relative a la sécurité"
    assert RG.cited_title("LAW ON THE SECURITE FUND", {}, "en") == "Law on the securite fund"


def test_a_lone_numeral_and_the_name_after_its_dash_are_written_as_the_text_writes_them():
    nodes = paragraphs(
        "Amasezerano yashyiriweho umukono i Zorbeni I - Nemqua kuwa 13 Gashyantare 2031 yemejwe."
    )
    title = RG.cited_title(
        "ITEGEKO RYEMERERA AMASEZERANO YASHYIRIWEHO UMUKONO I ZORBENI I - NEMQUA KUWA 13 GASHYANTARE 2031",
        RG.names_in(nodes, "rw"),
        "rw",
        nodes=nodes,
    )
    assert "umukono i Zorbeni I - Nemqua kuwa" in title or "umukono i zorbeni I - Nemqua kuwa" in title


def test_a_word_misprinted_in_the_text_and_a_country_in_brackets():
    nodes = paragraphs("Vu l'arrete en vigueur, signé à Zorville (Quelb) le 5 mai 2031 par la Banque.")
    title = RG.cited_title(
        "ARRETE MINISTERIEL N° 1/2031 ETABLISSANT L'ACCORD SIGNE A ZORVILLE (QUELB) LE 5 MAI 2031",
        {},
        "fr",
        nodes=nodes,
    )
    assert title == "Arrêté ministériel n° 1/2031 établissant l'accord signé à zorville (Quelb) le 5 mai 2031"
