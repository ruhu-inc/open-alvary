"""Structure rules for the regional bodies' texts of articles (aa-uemoa-1, aa-cima-1, aa-cemac-1, aa-treaty-1),
calibrated on 341 texts on 2026-12-16.

The excerpts are invented: each keeps the shape of a real text (its headings, numbering and edge cases) with its
words replaced, so no official text is reproduced here. Add only invented text."""

import pytest
from test_structure_families import spans_nest
from test_text_publication import build, by_locator, head, para

from workbench import structure


def item(text, **extra):
    return para(text, "list_item", **extra)


def kinds(result, kind):
    return [node for node in result.nodes if node.kind == kind]


def codes(result, level):
    return sorted(issue.code for issue in result.issues if issue.level == level)


def read(pages, jurisdiction, document_type, language="fr"):
    text, result = build(pages, structure.RULES[(jurisdiction, document_type)], language)
    spans_nest(text, result)  # every line held once, whatever the shape
    return result


PREAMBLE = [
    para("Le Gouverneur de la Banque des Zorbels,"),
    para("Vu le Traité des Zorbels, notamment en son article 7 ;"),
    head("D E C I D E :"),
]
CLOSING = para("Fait à Zorville, le 3 juin 2032 Le Gouverneur Ada ZORBEL")


def uemoa(*pages, kind="instructions"):
    return read(list(pages), "aa-uemoa", kind)


@pytest.mark.parametrize(
    ("jurisdiction", "document_type", "rules"),
    [
        ("aa-uemoa", "directive", "aa-uemoa-1"),
        ("aa-uemoa", "law", "aa-uemoa-1"),
        ("aa-uemoa", "charter", "aa-treaty-1"),
        ("aa-cima", "circular", "aa-cima-1"),
        ("aa-cemac", "treaty", "aa-cemac-1"),
        ("aa-oapi", "agreement", "aa-treaty-1"),
    ],
)
def test_each_body_has_its_rules(jurisdiction, document_type, rules):
    assert structure.RULES[(jurisdiction, document_type)] == rules


def test_an_instruction_with_its_titles_articles_closing_and_annexes():
    result = uemoa(
        [
            head("INSTRUCTION N°009-09-2032 RELATIVE AUX ZORBELS"),
            *PREAMBLE,
            head("TITRE PREMIER : DISPOSITIONS GENERALES"),
            head("Article premier : Objet"),
            para("La présente instruction fixe le régime des zorbels."),
            head("Article 2"),
            head("Définitions"),
            para("Au sens de la présente instruction, on entend par :"),
            item("1. zorbel : un objet rond ;"),
            item("2. annexe : une pièce jointe."),
            head("TITRE II : DISPOSITIONS FINALES"),
            para("Article 3 Les zorbels sont comptés chaque année."),
            CLOSING,
        ],
        [head("ANNEXES"), head("ANNEXE 1 : ETAT DES ZORBELS"), para("Nombre de zorbels")],
        [head("ANNEXE 1 : ETAT DES ZORBELS"), para("Nom du déclarant"), head("Annexe 2"), para("Reçu")],
    )
    assert result.rules_id == "aa-uemoa-1" and not result.issues
    assert [n.locator for n in kinds(result, "title")] == ["title_1", "title_ii"]
    assert [(n.locator.rsplit("__", 1)[-1], n.heading) for n in kinds(result, "article")][:2] == [
        ("art_1", "Objet"),
        ("art_2", "Définitions"),
    ]
    assert len(kinds(result, "article")) == 3
    assert [n.locator for n in kinds(result, "annex")] == ["annex", "annex_1", "annex_2"]
    assert by_locator(result)["annex_1"].heading == "ETAT DES ZORBELS"
    assert len(kinds(result, "notice")) == 1


def test_the_contents_end_at_the_bodys_first_division():
    result = uemoa(
        [
            head("LOI UNIFORME PORTANT REGLEMENTATION DES ZORBELS"),
            head("SOMMAIRE"),
            para("TITRE I : CHAMP ............ 2"),
            para("Article 1 : Objet ............ 2"),
            para("TITRE II : PEINES ............ 3"),
        ],
        [
            head("TITRE I : CHAMP"),
            head("Article 1 : Objet"),
            para("La présente loi régit les zorbels."),
            head("TITRE II : PEINES"),
            head("Article 2 : Amende"),
            para("L'amende est de neuf zorbels."),
        ],
        kind="law",
    )
    assert not result.errors and not codes(result, "warning")
    assert len(by_locator(result)["contents"].leaves) == 4
    assert len(kinds(result, "title")) == 2 and len(kinds(result, "article")) == 2


def test_a_title_over_several_lines_and_a_division_printed_again_at_the_head_of_a_page():
    result = uemoa(
        [
            head("DIRECTIVE N° 09/2032/CM/ZORBEL PORTANT REGIME DES ZORBELS"),
            head("CHAPITRE PREMIER"),
            head("STATUT JURIDIQUE"),
            head("DES ZORBELS"),
            head("Article premier"),
            para("Les zorbels ont un statut."),
            head("CHAPITRE II : CONTROLE"),
            head("Article 2"),
            para("Les zorbels sont contrôlés."),
        ],
        [
            head("CHAPITRE II : CONTROLE"),
            para("Le contrôle est annuel."),
            head("Article 3"),
            para("Il est gratuit."),
        ],
        kind="directive",
    )
    chapters = kinds(result, "chapter")
    assert [n.heading for n in chapters] == ["STATUT JURIDIQUE DES ZORBELS", "CONTROLE"]
    assert codes(result, "warning") == ["running_head"]
    assert [n.locator.rsplit("__", 1)[-1] for n in kinds(result, "article")] == ["art_1", "art_2", "art_3"]


def test_the_articles_of_an_annexed_law_are_the_annexs():
    result = uemoa(
        [
            head("DECISION N° 09/12/2032/CM/ZORBEL PORTANT ADOPTION DU PROJET DE LOI UNIFORME"),
            *PREAMBLE,
            head("Article premier"),
            para("Est adopté le projet annexé."),
            CLOSING,
        ],
        [
            head("ANNEXE"),
            para("(Projet à reprendre par chaque Etat)"),
            head("CHAPITRE I : CHAMP"),
            head("Article premier"),
            para("La loi régit les zorbels."),
            head("Article 2"),
            para("Elle est publiée."),
        ],
        kind="order",
    )
    assert not result.issues
    assert [n.locator for n in kinds(result, "article")] == [
        "art_1",
        "annex_1__art_1",
        "annex_1__art_2",
    ]


def test_an_article_headed_annexes_is_not_an_annex():
    result = read(
        [
            [
                head("ACCORD DE ZORVILLE INSTITUANT L'ORGANISATION DES ZORBELS"),
                head("Article 1"),
                head("Objet"),
                para("(1) Il est créé une organisation."),
                head("Article 2"),
                head("Annexes"),
                para("(1) Les annexes portent sur les zorbels."),
            ]
        ],
        "aa-oapi",
        "agreement",
    )
    assert not kinds(result, "annex") and by_locator(result)["art_2"].heading == "Annexes"


def test_the_codes_quoted_articles_run_to_the_regulations_own_next_article():
    result = read(
        [
            [
                head("REGLEMENT N° 009/CIMA/ZORBEL/2032"),
                head("MODIFIANT LE CODE DES ZORBELS"),
                head("DECIDE :"),
                para(
                    "ARTICLE 1ER : Les articles 329-3 et 330-2 du Code sont modifiés et complétés comme suit :"
                ),
                head("Article 329-3 : Capital"),
                para("Le capital est de « neuf » zorbels."),
                head("Article 330-2 : Fonds"),
                para("Le fonds est de trois zorbels."),
                para("ARTICLE 3 : Le présent règlement sera publié au Bulletin des zorbels."),
                CLOSING,
            ]
        ],
        "aa-cima",
        "regulation",
    )
    assert [n.locator for n in kinds(result, "article")] == ["art_1", "art_3"]
    (quotation,) = kinds(result, "quotation")
    assert quotation.locator.startswith("art_1") and len(quotation.leaves) == 4
    assert len(kinds(result, "notice")) == 1


def test_a_regulation_printing_the_codes_articles_alone_keeps_their_numbers():
    result = read(
        [
            [
                head("REGLEMENT N° 008/CIMA/ZORBEL/2032"),
                head("DECIDE"),
                head("Article 335-1"),
                head("Représentation des zorbels"),
                para("Les zorbels sont représentés."),
                head("Article 335-12"),
                para("Ils sont évalués."),
            ]
        ],
        "aa-cima",
        "regulation",
    )
    assert [n.locator for n in kinds(result, "article")] == ["art_335-1", "art_335-12"]
    assert "missing_article" not in codes(result, "warning")


def test_a_manual_annexed_before_its_own_annex_1():
    result = read(
        [
            [
                head("REGLEMENT N° 09/32/ZORBEL/CM PORTANT ADOPTION DU MANUEL"),
                head("Article premier. -"),
                para("Est adopté le Manuel des zorbels."),
                CLOSING,
            ],
            [
                para("Annexe au Règlement N° 09/32/ZORBEL/CM portant Manuel des zorbels"),
                head("INTRODUCTION"),
                para("1. Le manuel est simple."),
                head("ANNEXE 1 – CALENDRIER"),
                para("A-Suivi régulier"),
            ],
        ],
        "aa-cemac",
        "regulation",
    )
    assert not result.issues
    assert [n.locator for n in kinds(result, "annex")] == ["annex", "annex_1"]


def test_cemacs_english_edition():
    result = read(
        [
            [
                para("CENTRAL ZORBEL COMMUNITY Directive No. 09/32/ZORBEL on zorbels"),
                para("Article 1: This Directive defines zorbels."),
                head("CHAPTER I: GENERAL PROVISIONS"),
                head("Section 1: Definitions"),
                para("Article 2: A zorbel is round."),
                para("Done in Zorville, on 3 June 2032"),
            ]
        ],
        "aa-cemac",
        "directive",
        "en",
    )
    assert not result.issues and len(kinds(result, "article")) == 2 and len(kinds(result, "notice")) == 1


def test_numbers_the_articles_skip_and_a_second_text_are_reported():
    result = uemoa(
        [
            head("INSTRUCTION N°008-09-2032 RELATIVE AUX ZORBELS"),
            *PREAMBLE,
            head("Article premier : Objet"),
            para("Les zorbels sont régis."),
            head("Articles 2 : Suivi"),
            para("Ils sont suivis."),
            head("Article 5 : Fin"),
            para("La présente instruction entre en vigueur."),
            CLOSING,
        ],
        [
            head("INSTRUCTION N°007-09-2032 RELATIVE AUX BOULES"),
            head("Article premier : Objet"),
            para("Les boules sont régies."),
            head("Article 2 : Fin"),
            para("Elles sont rondes."),
        ],
    )
    assert codes(result, "warning") == ["another_text", "missing_article"]
    (gap,) = [i for i in result.issues if i.code == "missing_article"]
    assert "3 to 4 not found" in gap.message


def test_a_skipped_number_is_noted_at_an_article_whose_words_all_stand_in_its_alineas():
    """ "Article 4 : Les zorbels …" on one line: the article holds nothing itself. The note once had nowhere to go, and
    the whole text failed (G3, 2026-12-16)."""
    result = uemoa(
        [
            head("INSTRUCTION N°008-09-2032 RELATIVE AUX ZORBELS"),
            *PREAMBLE,
            para("Article 1 : Les zorbels sont régis."),
            para("Article 2 : Les zorbels sont suivis."),
            para("Article 4 : La présente instruction entre en vigueur."),
            para("Elle est publiée."),
            CLOSING,
        ]
    )
    (gap,) = [i for i in result.issues if i.code == "missing_article"]
    assert (gap.page, gap.message) == (1, "Article 4 follows 2: 3 not found")


def test_words_before_a_date_do_not_close_an_instruction():
    result = uemoa(
        [
            head("INSTRUCTION N°006-09-2032 RELATIVE AUX ZORBELS"),
            head("Article premier"),
            para("Au plus tard, le 1er jour ouvré suivant la fin du semestre, les zorbels sont comptés."),
            head("Article 2"),
            para("Au plus tard, le 1er jour ouvré du mois, ils sont publiés."),
        ]
    )
    assert len(kinds(result, "article")) == 2 and not kinds(result, "notice")


def test_a_letter_without_articles_is_one_document_and_lost_articles_are_an_error():
    letter = uemoa([head("AVIS N° 009-09-2032"), para("Les zorbels sont ronds.")], kind="regulatory_notice")
    assert not letter.issues and not kinds(letter, "article")
    lost = uemoa(
        [
            head("INSTRUCTION N°005-09-2032"),
            para("article 1 les zorbels sont ronds"),
            para("article 2 les zorbels sont lourds"),
        ]
    )
    assert codes(lost, "error") == ["provisions_missing"]


def test_another_languages_edition_is_refused():
    result = read(
        [[head("INSTRUCTION No. 9"), para("Article 1: Zorbels.")]], "aa-uemoa", "instructions", "en"
    )
    assert codes(result, "error") == ["no_structure_rules"]
