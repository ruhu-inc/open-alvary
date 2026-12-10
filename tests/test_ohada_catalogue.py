"""The OHADA catalogue (ingestion.countries.ohada): each wave 1 source's listing read into ledger items from
small invented answers (titles, ids and addresses are made up; no real document text): paging, what is
rejected and why, files off the bodies' hosts (Google Drive, SharePoint) listed without a file and never
requested, files under robots-disallowed paths refused, languages and kinds, and a run read again from
its kept answers."""

import json
from dataclasses import replace

import pytest

from ingestion import catalogue_engine as engine
from ingestion import polite
from ingestion.countries import ohada
from ingestion.countries.ohada import readers as r
from schema import kinds

SOURCES = ohada.SOURCES


class Site:
    """Invented answers by address in place of a polite client. `disallowed` are address prefixes
    robots.txt disallows: asking for one fails the test, as the polite client would refuse it."""

    def __init__(self, pages: dict, disallowed=(), robots=None):
        self.pages, self.disallowed = pages, disallowed
        self.asked: list[str] = []
        self.requests: dict[str, int] = {}
        self.refused_paths: list[str] = []
        self.robots = robots or {}
        self.record = None

    def get(self, url, limit=None, head=None, hosts=None, headers=None):
        assert not any(url.startswith(p) for p in self.disallowed), f"asked for a disallowed path: {url}"
        assert "drive.google.com" not in url and "sharepoint.com" not in url, f"asked off the hosts: {url}"
        self.asked.append(url)
        answer = self.pages.get(url)
        if answer is None:
            answer = (404, {}, b"")
        status, headers_, body = answer if isinstance(answer, tuple) else (200, {}, answer)
        if not isinstance(body, bytes | str):
            body = json.dumps(body)
        if isinstance(body, str):
            body = body.encode()
        host = url.split("/")[2]
        self.requests[host] = self.requests.get(host, 0) + 1
        got = polite.Answer(url, url, status, headers_, body, [])
        if self.record:
            self.record(got)
        return got

    def permits(self, url):
        return not any(url.startswith(p) for p in self.disallowed)

    def robots_state(self):
        return self.robots

    def close(self):
        pass


def read(source_id: str, site: Site) -> engine.Found:
    found = engine.Found(source_id, ohada.TYPES)
    ohada.READERS[source_id](site, found, {}, log=lambda m: None)
    return found


def wp(entries, pages=1):
    return (200, {"x-wp-totalpages": str(pages)}, entries)


def post(id_, title, link, content, categories=(70,), date="2030-01-02T10:00:00"):
    return {
        "id": id_,
        "date": date,
        "modified": date,
        "slug": link.rstrip("/").rsplit("/", 1)[-1],
        "link": link,
        "title": {"rendered": title},
        "content": {"rendered": content},
        "categories": list(categories),
    }


# --- what the listings say -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("1er janvier 2031", "2031-01-01"),
        ("le 4 décembre 2030 à Lomé", "2030-12-04"),
        ("Date d'adoption : 15 Décembre 2029", "2029-12-15"),
        ("November 23, 2029 in Conakry", "2029-11-23"),
        ("15 December 2029 in Lomé", "2029-12-15"),
        ("Adopté le 17/10/2028", "2028-10-17"),
        ("Publié le  2030-12-04", "2030-12-04"),
        ("31 février 2030", None),
        ("", None),
    ],
)
def test_french_and_english_dates(text, expected):
    assert r.fr_date(text) == expected


def test_sizes_numbers_and_bodies_as_listed():
    assert r.size_in("10 Mo") == 10 * 1024**2 and r.size_in("2 749 Ko") == 2749 * 1024
    assert r.size_in("12.858 Ko") == 12858 * 1024 and r.size_in("Télécharger (PDF, 20.5Mo)") == int(
        20.5 * 1024**2
    )
    assert r.number_in("Instruction n° 041-12-2030 relative aux kiosques") == "041-12-2030"
    assert r.number_in("Directive n° 07/2029/CM/UEMOA relative aux kiosques") == "07/2029/CM/UEMOA"
    assert r.number_in("Règlement N°004-30 Modifiant le Règlement N°001-21") == "004-30"
    assert r.organ_of("07/2029/CM/UEMOA", "directive") == "Conseil des Ministres de l'UEMOA"
    assert r.organ_of("041-12-2030", "instructions") == "BCEAO"
    assert r.fr_month("Edition Spéciale Nov. 2029") == "2029-11"


@pytest.mark.parametrize(
    "theme, title, kind",
    [
        ("Instruction", "Instruction n° 1 relative aux kiosques", "instructions"),
        ("Avis", "Avis N° 0099 aux kiosques", "regulatory_notice"),
        ("Décision", "Décision n°9 du 1/1/2030/CM/UMOA", "order"),
        ("Directive", "Directive n° 1/2030/CM/UEMOA", "directive"),
        ("Règlement", "Règlement n° 1/2030/CM/UEMOA", "regulation"),
        ("Loi uniforme", "Loi uniforme relative aux kiosques", "law"),
        ("Statuts", "Statuts de la Banque des kiosques", "charter"),
        ("", "Règlement n° 2/2030 sur les kiosques", "regulation"),  # the title's first word
        ("", "Annexe à la Décision n°9 sur les kiosques", "order"),  # its first words
        ("", "Guide pour les kiosques", "guideline"),
        ("Kiosque", "Texte sur les kiosques", "other"),
    ],
)
def test_bceao_kinds_come_from_the_listed_type_or_the_title(theme, title, kind):
    assert r.bceao_kind(theme, title)[0] == kind


# --- OHADA: the treaties ---------------------------------------------------------------------------

TREATY_TEXT = "Adopté le 17/10/2031 à Kioskville (IMAGINARIA) Préambule " + "Article 1 Les kiosques. " * 120


def test_the_treaties_are_web_pages_and_other_reference_texts_are_left_out():
    url = SOURCES["ohada-treaties"]["url"] + "&page=1"
    site = Site(
        {
            url: wp(
                [
                    post(
                        1,
                        "Traité portant révision du Traité des kiosques",
                        "https://www.ohada.org/traite-kiosques/",
                        f"<p>{TREATY_TEXT}</p>",
                        (80,),
                    ),
                    post(
                        2,
                        "Règlements &#038; décisions",
                        "https://www.ohada.org/reglements-kiosques/",
                        "<p>x</p>",
                        (80,),
                    ),
                ]
            )
        }
    )
    found = read("ohada-treaties", site)
    treaty = found.items["https://www.ohada.org/traite-kiosques/"]
    assert treaty["type"] == "treaty" and treaty["record_url"] == treaty["url"]
    listed = treaty["listed"]
    assert (
        listed["adopted"] == "2031-10-17" and listed["place"] == "Kioskville" and listed["language"] == "fr"
    )
    assert listed["articles"] == 1 and "content" not in treaty["listed_raw"]
    assert [x["reason"] for x in found.rejected] == ["not a treaty (the category's other reference text)"]
    assert ohada.COUNTRY.html_sources == {"ohada-treaties"}


def test_no_treaty_in_the_category_stops_the_source():
    url = SOURCES["ohada-treaties"]["url"] + "&page=1"
    with pytest.raises(engine.SourceStopped, match="no treaty"):
        read("ohada-treaties", Site({url: wp([])}))


# --- OHADA: the Uniform Acts ------------------------------------------------------------------------

DATES = (
    "<p><strong>Date et lieu d’adoption</strong> : {adopted} à Kioskville (Imaginaria)<br/>"
    "<strong>Date de publication au Journal Officiel de l’OHADA</strong> : {jo}<br/>"
    "<strong>Date d’entrée en vigueur</strong> : {force}</p>"
)


def tabbed(title, adopted, jo, force, presentation, tab, phone=""):
    """An Act page as the portal builds it: tabs (the presentation beside the dates; a download tab), and
    a phone view the desktop hides."""
    return (
        '<div class="elementor-tabs">'
        f'<div class="elementor-tab-content" role="tabpanel"><h1>{title}</h1>'
        f"{DATES.format(adopted=adopted, jo=jo, force=force)}{presentation}</div>"
        f'<div class="elementor-tab-content" role="tabpanel"><h3>KIO: Téléchargement</h3>{tab}</div>'
        "</div>"
        f'<div class="elementor-hidden-desktop">{phone}</div>'
    )


def a(href, text=""):
    return f'<a href="{href}">{text}</a>'


BIBLIO = "http://biblio.ohada.org/pmb/opac_css/doc_num.php?explnum_id="
NOTICE = "https://biblio.ohada.org/pmb/opac_css/index.php?lvl=notice_display&id=77"
NOTICE_PAGE = (
    "<html><body><div>Titre : Acte uniforme relatif aux kiosques révisé Auteurs : OHADA , Auteur "
    "Type de document : Ouvrage Editeur : Yaoundé : OHADA , 2030 Format : 64 p. Langues : Français "
    "Catégories : Droit OHADA</div>"
    '<a href="https://biblio.ohada.org/doc_num.php?explnum_id=9001">Acte uniforme kiosques 2030</a>'
    "</body></html>"
)


def test_uniform_acts_keep_dated_files_and_leave_out_page_errors_drive_links_and_drafts():
    french = SOURCES["ohada-uniform-acts"]["url"] + "&page=1"
    english = SOURCES["ohada-uniform-acts"]["english"] + "&page=1"
    older = DATES.format(adopted="10 avril 1999", jo="1er juin 1999", force="31 août 1999")
    pages = [
        # the current Act (2030) and, in the phone view, the 1999 version it replaced
        post(
            1,
            "Droit des kiosques",
            "https://www.ohada.org/droit-des-kiosques/",
            tabbed(
                "Acte uniforme relatif aux kiosques",
                "17 octobre 2030",
                "15 novembre 2030",
                "16 février 2031",
                a(f"{BIBLIO}700", "[ Télécharger ]"),
                a(f"{BIBLIO}700", "[ Télécharger ]") + a(f"{BIBLIO}701", "[ Télécharger ]"),
                phone=f"<div><h3>Acte uniforme relatif aux kiosques</h3>{older}{a(BIBLIO + '600')}</div>",
            ),
        ),
        # another Act whose download tab links the 1999 file: a page error; its record read for its file
        post(
            2,
            "Droit des étals",
            "https://www.ohada.org/droit-des-etals/",
            tabbed(
                "Acte uniforme relatif aux étals",
                "30 janvier 2029",
                "4 février 2029",
                "5 mai 2029",
                a(NOTICE),
                a(f"{BIBLIO}600"),
            ),
        ),
        # an Act linked only on Google Drive, with its application guide
        post(
            3,
            "Acte uniforme relatif aux comptes des kiosques",
            "https://www.ohada.org/comptes-des-kiosques/",
            tabbed(
                "Acte uniforme relatif aux comptes des kiosques",
                "22 décembre 2029",
                "22 février 2030",
                "1er janvier 2031 pour les kiosques, et 1er janvier 2032 pour les étals. Adopté en complément",
                a("https://drive.google.com/file/d/KIOSK123/view")
                + a(
                    "https://www.ohada.org/wp-content/uploads/2030/04/KIOSK-GUIDE-D-APPLICATION.pdf", "Guide"
                ),
                "",
            ),
        ),
        # the CCJA's rules (no tabs) and a draft with no adoption date
        post(
            4,
            "Règlement d’Arbitrage des kiosques",
            "https://www.ohada.org/reglement-kiosques/",
            "<p><strong>Date d’adoption : 23 novembre 2029</strong></p>"
            + a("https://www.ohada.org/attachments/article/9/Reglement-Kiosques-2029.pdf", "Règlement"),
            (71,),
        ),
        post(
            5,
            "L’harmonisation du droit des kiosques",
            "https://www.ohada.org/kiosques-projet/",
            "<p>Étude</p>",
        ),
    ]
    english_pages = [
        post(
            11,
            "Kiosk law",
            "https://www.ohada.org/en/kiosk-law/",
            "<p>Date and place of adoption: October 17, 2030 in Kioskville</p>"
            + a(f"{BIBLIO}700")
            + a("https://www.ohada.org/attachments/article/5/AU_Kiosks-EN_Unofficial_Translation.pdf", "EN"),
            (81,),
        )
    ]
    site = Site({french: wp(pages), english: wp(english_pages), r.biblio_notice("77"): NOTICE_PAGE})
    found = read("ohada-uniform-acts", site)
    current = found.items[r.biblio_file("700")]
    listed = current["listed"]
    assert current["type"] == "act" and listed["linked_from"] == "presentation"
    assert (listed["adopted"], listed["journal_officiel_date"], listed["in_force"]) == (
        "2030-10-17",
        "2030-11-15",
        "2031-02-16",
    )
    assert listed["place"] == "Kioskville (Imaginaria)" and listed["status"].startswith("in force")
    assert listed["page_link"] == f"{BIBLIO}700" and listed["language"] == "fr"
    assert current["also_listed_as"][0]["listed"]["page_language"] == "en"  # the English page's link
    assert found.items[r.biblio_file("701")]["listed"]["linked_from"] == "download tab"
    replaced = found.items[r.biblio_file("600")]["listed"]
    assert replaced["adopted"] == "1999-04-10" and replaced["status"].startswith("superseded")
    from_record = found.items[r.biblio_file("9001")]["listed"]
    assert from_record["pages"] == 64 and from_record["language"] == "fr"
    assert from_record["library_title"] == "Acte uniforme relatif aux kiosques révisé"
    rules = found.items["https://www.ohada.org/attachments/article/9/Reglement-Kiosques-2029.pdf"]
    assert rules["type"] == "rules" and rules["listed"]["adopted"] == "2029-11-23"
    reasons = sorted(x["reason"] for x in found.rejected)
    assert reasons == [
        "a page error: the page's download tab links the file another Act's page presents",
        "an application guide, not the Act: left out",
        "the page gives no adoption date (a draft or a study, not an adopted Act)",
    ]
    translation, drive = sorted(found.without_file, key=lambda x: x["reason"])
    assert (
        translation["reason"].startswith("an unofficial English translation")
        and translation["language"] == "en"
    )
    assert drive["reason"] == "linked only on drive.google.com, off OHADA's own hosts: never fetched"
    assert drive["in_force_text"] == "1er janvier 2031 pour les kiosques, et 1er janvier 2032 pour les étals"
    assert not any("drive.google" in u for u in site.asked)
    assert found.cursor["library_records_read"] == 1


# --- OHADA: the Journal officiel --------------------------------------------------------------------

UP = "https://www.ohada.org/wp-content/uploads"


def media(id_, path, post_id=None, size=None, title=None, date="2030-10-27T10:00:00"):
    return {
        "id": id_,
        "date": date,
        "source_url": f"{UP}/{path}",
        "title": {"rendered": title or path.rsplit("/", 1)[-1][:-4]},
        "media_details": {"filesize": size} if size else {},
        "post": post_id,
    }


def test_the_journal_officiel_is_read_from_its_posts_and_the_media_feed():
    source = SOURCES["ohada-jo"]
    posts_url = source["url"] + "&page=1"
    feed = f"{source['media']}&_fields={r.MEDIA_FIELDS}"
    sharepoint = "https://ohada-my.sharepoint.com/:b:/g/personal/kiosk/ABC?e=1"
    site = Site(
        {
            posts_url: wp(
                [
                    post(
                        1,
                        "Journal Officiel N° 41",
                        "https://www.ohada.org/journal-officiel-n-41/",
                        "",
                        (342,),
                    ),
                    post(
                        2,
                        "Journal Officiel N° 42",
                        "https://www.ohada.org/journal-officiel-n-42/",
                        f'<iframe src="{UP}/2016/05/7.pdf"></iframe>',
                        (342,),
                    ),
                    post(
                        3,
                        "Journal Officiel OHADA N°43",
                        "https://www.ohada.org/jo-n43/",
                        a(sharepoint, "JO_43.pdf"),
                        (342,),
                    ),
                    post(
                        4,
                        "Édition spéciale du 15 février 2029",
                        "https://www.ohada.org/se-2029/",
                        "<p>x</p>",
                        (342,),
                    ),
                    post(
                        5,
                        "Journal Officiel – Edition Spéciale Nov. 2028",
                        "https://www.ohada.org/se-nov-2028/",
                        "<h3>Compilation de la version anglaise</h3>",
                        (342,),
                    ),
                ]
            ),
            f"{feed}&page=1": wp(
                [
                    media(10, "2016/05/JO_OHADA_journal_officiel_n_41.pdf", 1, title="JO n 41"),
                    media(11, "2016/05/JO_OHADA_journal_officiel_n_41-1.pdf", date="2030-10-28T10:00:00"),
                    media(12, "2016/05/JO_OHADA_journal_officiel_n_28.pdf"),
                    media(13, "2030/01/Programme-des-kiosques.pdf", size=1000),
                ],
                pages=2,
            ),
            f"{feed}&page=2": wp(
                [
                    media(14, "2016/11/jo-ohada-se-nov2028-official-translation.pdf", 5, size=9000),
                    media(15, "2016/05/7-1.pdf", date="2030-10-29T10:00:00"),
                ],
                pages=2,
            ),
        }
    )
    found = read("ohada-jo", site)
    first = found.items[f"{UP}/2016/05/JO_OHADA_journal_officiel_n_41.pdf"]["listed"]
    assert first["issue"] == 41 and first["title"] == "Journal Officiel N° 41" and first["language"] == "fr"
    again = found.items[f"{UP}/2016/05/JO_OHADA_journal_officiel_n_41-1.pdf"]["listed"]
    assert again["reupload_of"] == f"{UP}/2016/05/JO_OHADA_journal_officiel_n_41.pdf"
    assert again["title"] == "Journal Officiel N° 41"  # its issue's post, by the issue number
    big = found.items[f"{UP}/2016/05/JO_OHADA_journal_officiel_n_28.pdf"]["listed"]
    assert big["size_bytes"] == 45744472 and big["size_from"].startswith("the survey")
    assert found.items[f"{UP}/2016/05/7.pdf"]["listed"]["issue"] == 42
    linked_again = found.items[f"{UP}/2016/05/7-1.pdf"]["listed"]
    assert linked_again["issue"] == 42 and linked_again["reupload_of"] == f"{UP}/2016/05/7.pdf"
    english = found.items[f"{UP}/2016/11/jo-ohada-se-nov2028-official-translation.pdf"]["listed"]
    assert english["language"] == "en" and english["special_edition"] and english["edition_date"] == "2028-11"
    assert english["size_bytes"] == 9000
    assert f"{UP}/2030/01/Programme-des-kiosques.pdf" not in found.items
    reasons = {x["title"]: x["reason"] for x in found.without_file}
    assert reasons["Journal Officiel OHADA N°43"].startswith("linked only on OHADA's SharePoint")
    assert (
        reasons["Édition spéciale du 15 février 2029"]
        == "the post links or attaches no Journal officiel file"
    )
    assert not any("sharepoint" in u for u in site.asked)
    assert found.notes == ["1 other PDFs in the media feed are not Journal officiel files: left out"]
    assert found.cursor["media"] == 6 and found.cursor["reuploads"] == 2


def test_a_journal_officiel_file_under_a_disallowed_path_is_refused_never_requested():
    source = SOURCES["ohada-jo"]
    feed = f"{source['media']}&_fields={r.MEDIA_FIELDS}"
    site = Site(
        {
            source["url"] + "&page=1": wp([]),
            f"{feed}&page=1": wp([media(1, "2016/05/JO_OHADA_journal_officiel_n_44.pdf")]),
        },
        disallowed=[f"{UP}/2016/"],
    )
    found = read("ohada-jo", site)
    assert found.items[f"{UP}/2016/05/JO_OHADA_journal_officiel_n_44.pdf"]["refused"]


def test_ccja_decisions_are_held_for_wave_2():
    assert "30 seconds" in SOURCES["ccja-decisions"]["held"] and SOURCES["ccja-decisions"]["wave"] == 2
    with pytest.raises(engine.SourceStopped, match="held"):
        read("ccja-decisions", Site({}))


# --- BCEAO ---------------------------------------------------------------------------------------

BCEAO = SOURCES["bceao"]["url"]


def bceao_row(slug, theme, title, date):
    return (
        f'<div class="itemReg views-row"><a href="/fr/reglementations/{slug}\n  ">'
        f'<span class="theme">{theme}</span><span class="desc">{title}</span>'
        f'<span class="date">Publié le  {date}</span></a></div>'
    )


def bceao_record(title, summary, files, date="2030-12-04"):
    links = "".join(f'<div class="docLink"><a href="{f}">Télécharger</a></div>' for f in files)
    return (
        f"<html><body><h1>{title}</h1>"
        '<div class="sidebar"><a class="file" href="/sites/default/files/2029-07/Rapport.pdf">Rapport</a></div>'
        f'<div class="cntActusWrp"><time datetime="{date}T12:00:00Z">x</time><div class="desc"><p>{summary}</p>'
        f'<div class="docDesc">{links}</div></div></div><h1>BCEAO NEWS</h1></body></html>'
    )


def test_bceao_pages_its_listing_reads_each_record_and_completes_cut_titles():
    full = "Instruction n° 041-12-2030 relative aux kiosques islamiques dans l’Union des kiosques imaginaires"
    site = Site(
        {
            BCEAO: "<html>"
            + bceao_row("instruction-041", "Instruction", full[:60] + "…", "2030-12-04")
            + bceao_row(
                "directive-07", "Directive", "Directive n° 07/2029/CM/UEMOA relative aux étals", "2029-07-02"
            )
            + '<a href="?page=1">2</a><a href="?page=1">Last page »</a></html>',
            f"{BCEAO}?page=1": "<html>"
            + bceao_row("avis-0099", "Avis", "Avis N° 0099 relatif aux kiosques", "2030-10-02")
            + '<div class="itemReg"><a href="/sites/default/files/2017-11/annexe_decision_9.pdf">'
            + '<span class="theme"></span><span class="desc">Annexe à la Décision n°9 sur les kiosques</span>'
            + '<span class="date">Publié le 2017-11-02</span></a></div>'
            + '<div class="itemReg"><a href=""><span class="theme">Instruction</span>'
            + '<span class="desc">Instruction aux kiosques</span><span class="date">Publié le 1999-01-02</span>'
            + "</a></div></html>",
            f"{BCEAO}/instruction-041": bceao_record(
                full,
                "La BCEAO a pris, le 4 décembre 2030, l’Instruction. Ce texte, qui entre en vigueur le 1er janvier "
                "2031, précise les kiosques.",
                ["/sites/default/files/2030-12/INSTRUCTION%20041.pdf"],
            ),
            f"{BCEAO}/directive-07": bceao_record(
                "Directive n° 07/2029/CM/UEMOA relative aux étals",
                "Directive.",
                ["/sites/default/files/2029-07/Directive-07.pdf", "/sites/default/files/2029-07/Etals.xlsx"],
            ),
            f"{BCEAO}/avis-0099": bceao_record("Avis N° 0099 relatif aux kiosques", "Avis.", []),
        }
    )
    found = read("bceao", site)
    instruction = found.items["https://www.bceao.int/sites/default/files/2030-12/INSTRUCTION%20041.pdf"]
    listed = instruction["listed"]
    assert instruction["type"] == "instructions" and listed["title"] == full and listed["title_from"]
    assert listed["number"] == "041-12-2030" and listed["enacting_body"] == "BCEAO"
    assert (listed["taken"], listed["in_force"], listed["published"]) == (
        "2030-12-04",
        "2031-01-01",
        "2030-12-04",
    )
    assert listed["language"] == "fr" and "Télécharger" not in listed["summary"]
    directive = found.items["https://www.bceao.int/sites/default/files/2029-07/Directive-07.pdf"]
    assert (
        directive["type"] == "directive"
        and directive["listed"]["enacting_body"] == "Conseil des Ministres de l'UEMOA"
    )
    assert "https://www.bceao.int/sites/default/files/2029-07/Rapport.pdf" not in found.items  # the sidebar's
    assert [x["reason"] for x in found.rejected] == ["a XLSX file, not a document format the fetch takes"]
    annex = found.items["https://www.bceao.int/sites/default/files/2017-11/annexe_decision_9.pdf"]
    assert annex["type"] == "order" and annex["listed"]["linked_from"] == "the listing (no record page)"
    assert annex["listed"]["year"] == 2017 and "record_url" not in annex
    assert [(x["type"], x["reason"]) for x in found.without_file] == [
        ("regulatory_notice", "the record page links no file"),
        ("instructions", "the listing entry links nothing"),
    ]
    assert found.cursor == {
        "entries": 5,
        "listing_pages": 2,
        "record_pages_read": 3,
        "institutional_texts": 1,  # the seed; the institutional page is not answered here
    }
    assert f"the institutional page ({INSTITUTIONAL}) answered HTTP 404" in found.notes


INSTITUTIONAL = SOURCES["bceao"]["institutional"]["url"]


def test_bceao_takes_the_union_s_founding_texts_from_its_institutional_page_and_leaves_its_reports():
    """Owner, 2026-12-08: the Treaty, the Bank's statutes and the Banking Commission's convention are not in
    the Réglementations listing; the page that links them also links reports, bulletins and a staff code."""
    files = "https://www.bceao.int/sites/default/files"
    page = (
        "<html>"
        f'<a href="{files}/2031-07/Rapport%20sur%20la%20politique%20monetaire.pdf">Rapport sur la politique '
        "monétaire - Juin 2031</a>"
        f'<a href="{files}/2017-11/TraiteUMOA2010.pdf">Traité de l’Union Monétaire Ouest Africaine (UMOA)</a>'
        f'<a href="{files}/2017-11/TraiteUMOA2010.pdf">Télécharger</a>'
        '<a href="/sites/default/files/inline-files/TraiteUMOA2010.pdf">Consulter le Traité de l\'UMOA</a>'
        f'<a href="{files}/2017-11/StatutsBCEAO2010.pdf">Statuts de la Banque Centrale des Etats de l’Afrique '
        "de l’Ouest (BCEAO)</a>"
        f'<a href="{files}/2017-11/ConventionCB2010.pdf">Convention régissant la Commission Bancaire de '
        "l’UMOA</a>"
        f'<a href="{files}/2017-12/annexe_convention.pdf">Annexe à la Convention régissant la Commission '
        "Bancaire de l’UMOA</a>"
        f'<a href="{files}/2017-11/code_d_ethique.pdf">Code d’éthique et de déontologie de la BCEAO</a>'
        "</html>"
    )
    site = Site(
        {
            BCEAO: "<html>"
            + bceao_row("avis-1", "Avis", "Avis N° 1 relatif aux kiosques", "2030-10-02")
            + "</html>",
            f"{BCEAO}/avis-1": bceao_record("Avis N° 1 relatif aux kiosques", "Avis.", []),
            INSTITUTIONAL: page,
        }
    )
    found = read("bceao", site)
    got = {i["listed"]["title"]: i["type"] for i in found.items.values()}
    assert got == {
        "Traité de l’Union Monétaire Ouest Africaine (UMOA)": "treaty",
        "Statuts de la Banque Centrale des Etats de l’Afrique de l’Ouest (BCEAO)": "charter",
        "Convention régissant la Commission Bancaire de l’UMOA": "agreement",
        "Annexe à la Convention régissant la Commission Bancaire de l’UMOA": "agreement",
        SOURCES["bceao"]["seeds"][0]["listed"]["title"]: "compilation",
    }
    treaty = found.items[f"{files}/2017-11/TraiteUMOA2010.pdf"]
    assert treaty["listed"]["year"] == 2010 and treaty["listed"]["linked_from"] == "the institutional page"


def test_an_empty_bceao_listing_stops_the_source():
    with pytest.raises(engine.SourceStopped, match="the page changed"):
        read("bceao", Site({BCEAO: "<html>maintenance</html>"}))


# --- CIMA ------------------------------------------------------------------------------------------

CIMA_PAGES = SOURCES["cima"]["pages"]


def cima_menu(base, years):
    items = "".join(
        f'<li class="listMenuElement"><a href="{base}?y={t}">Règlements {y}</a></li>' for y, t in years
    )
    return f"<html><ul>{items}</ul></html>"


def cima_table(heading, rows):
    body = "".join(
        f'<tr id="post-{n}"><td>{signed}</td><td>{title}</td><td>{a(href) if href else ""}</td></tr>'
        for n, (signed, title, href) in enumerate(rows)
    )
    return f'<html><div id="content"><h3>{heading}</h3><table><tbody>{body}</tbody></table></div></html>'


def test_cima_reads_year_tabs_bulletins_and_the_code_and_leaves_out_decisions():
    up = "https://cima-afrique.org/wp-content/uploads"
    reg, crca = CIMA_PAGES["regulations"], CIMA_PAGES["crca"]
    site = Site(
        {
            reg: cima_menu(reg, [(2030, 901), (2029, 900)]),
            f"{reg}?y=901": cima_table(
                "Règlements 2030 du Conseil des Ministres",
                [
                    (
                        "17 juillet 2030",
                        "Règlement N°004-30 Modifiant le Code des kiosques",
                        f"{up}/2030/07/Reglement-N°004-30.pdf",
                    ),
                    (
                        "18 juillet 2030",
                        "Décision N°001-30 portant sanction d'un kiosque",
                        f"{up}/2030/07/Decision.pdf",
                    ),
                ],
            ),
            f"{reg}?y=900": cima_table(
                "Règlements 2029 du Conseil des Ministres",
                [
                    ("2 mai 2029", "Règlement N°001-29 sur les étals", "https://www.cima-afrique.net/r.pdf"),
                    ("3 mai 2029", "Règlement N°002-29 sur les étals", "?y=900"),  # an empty download link
                ],
            ),
            crca: cima_menu(crca, [(2029, 800)]),
            f"{crca}?y=800": cima_table(
                "Règlements/Circulaires 2029",
                [("3 mars 2029", "Circulaire N°002 aux kiosques", f"{up}/2029/03/c.pdf")],
            ),
            CIMA_PAGES["bulletins"]: "<html>"
            + f'<article><a href="{up}/2030/03/BO-31.pdf"><span class="entry-docsx">2 749 Ko</span></a>'
            + "<h4>Bulletin officiel 31e édition</h4></article></html>",
            CIMA_PAGES[
                "code"
            ]: f"<html><title>CODE DES KIOSQUES</title>{a(up + '/2029/06/CODE.pdf', 'Télécharger (PDF, 20.5Mo)')}</html>",
        }
    )
    found = read("cima", site)
    regulation = found.items[f"{up}/2030/07/Reglement-N%C2%B0004-30.pdf"]["listed"]
    assert (
        regulation["number"] == "004-30"
        and regulation["signed"] == "2030-07-17"
        and regulation["year"] == 2030
    )
    assert found.items[f"{up}/2029/03/c.pdf"]["type"] == "circular"
    bulletin = found.items[f"{up}/2030/03/BO-31.pdf"]
    assert bulletin["type"] == "gazette" and bulletin["listed"]["edition"] == 31
    assert bulletin["listed"]["size_bytes"] == 2749 * 1024
    code = found.items[f"{up}/2029/06/CODE.pdf"]
    assert (
        code["type"] == "code" and code["record_url"] == CIMA_PAGES["code"] and code["listed"]["year"] == 2019
    )
    assert [(x["number"], x["reason"]) for x in found.without_file] == [("002-29", "the row links no file")]
    reasons = sorted(x["reason"] for x in found.rejected)
    assert reasons == [
        "a decision (decisions, communiqués and opinions wait for a later wave)",
        "off the source's hosts (www.cima-afrique.net)",
    ]


# --- OAPI ------------------------------------------------------------------------------------------

OAPI_PAGE = (
    "<html><p>Adopté en date du 2 mars 1979, l’Accord de Kiosques régit les kiosques. Cet Accord sert de loi "
    "nationale pour chacun des Etats. Il a fait l’objet d’une révision le 24 février 2001 et le 14 décembre "
    "2029. La suite.</p><p>Il comporte deux annexes :</p><div>les kiosques (Annexe I) ;</div>"
    "<div>les étals (annexe II).</div>"
    + "".join(
        a(f"https://www.oapi.int/wp-content/uploads/2030/11/{name}.pdf", f"Version {label}")
        for name, label in (
            ("fr", "Française"),
            ("en", "Anglaise"),
            ("es", "Espagnol"),
            ("pt", "Portuguaise"),
        )
    )
    + "</html>"
)


def test_oapi_keeps_french_and_english_and_lists_the_other_languages_without_a_file():
    found = read("oapi", Site({SOURCES["oapi"]["url"]: OAPI_PAGE}))
    french = found.items["https://www.oapi.int/wp-content/uploads/2030/11/fr.pdf"]
    listed = french["listed"]
    assert french["type"] == "agreement" and listed["language"] == "fr"
    assert listed["adopted"] == "1979-03-02" and listed["revised"] == ["2001-02-24", "2029-12-14"]
    assert listed["annexes"] == ["les kiosques (Annexe I)", "les étals (annexe II)"]
    assert found.items["https://www.oapi.int/wp-content/uploads/2030/11/en.pdf"]["listed"]["language"] == "en"
    assert sorted(x["language"] for x in found.without_file) == ["es", "pt"]
    assert all("wave 2" in x["reason"] for x in found.without_file)


# --- UEMOA ---------------------------------------------------------------------------------------


def test_uemoa_edocucenter_keeps_legal_texts_and_leaves_out_management_documents():
    url = SOURCES["uemoa-edocucenter"]["url"]
    rows = [
        ("1", "RECUEIL DE TEXTES SUR LES KIOSQUES", "/sites/default/files/2030-08/Recueil.pdf"),
        ("2", "RÈGLEMENT FINANCIER DES KIOSQUES", "/sites/default/files/2029-11/Reglement%20financier.pdf"),
        ("3", "PLAN STRATÉGIQUE DES KIOSQUES", "/sites/default/files/2030-12/Plan.pdf"),
    ]
    body = "".join(f"<tr><td>{n}</td><td>{t}</td><td>{a(h, 'Télécharger')}</td></tr>" for n, t, h in rows)
    found = read("uemoa-edocucenter", Site({url: f'<table class="tbdownload"><tbody>{body}</tbody></table>'}))
    host = "https://e-docucenter.uemoa.int/sites/default/files"
    assert found.items[f"{host}/2030-08/Recueil.pdf"]["type"] == "compilation"
    assert found.items[f"{host}/2029-11/Reglement%20financier.pdf"]["listed"]["uploaded"] == "2029-11"
    assert [x["title"] for x in found.rejected] == ["PLAN STRATÉGIQUE DES KIOSQUES"]


def test_uemoa_commission_failing_tls_stops_with_its_reason_never_bypassed():
    class Unreadable(Site):
        def get(self, url, **kw):
            raise polite.Disallowed("robots.txt of www.uemoa.int disallows /")

        def robots_state(self):
            return {
                "www.uemoa.int": {"note": "robots.txt unreachable (ConnectError: CERTIFICATE_VERIFY_FAILED)"}
            }

    with pytest.raises(engine.SourceStopped, match="TLS verification is never turned off"):
        read("uemoa-commission", Unreadable({}))
    assert SOURCES["uemoa-commission"]["fetch"] is False


# --- Commission Bancaire de l'UMOA and GABAC (wave 3, banking and fintech) --------------------------

CB = "https://www.cb-umoa.org"


def cb_entry(posted, title, href=None):
    """An entry of a subject page as the site renders it (date posted, title, 'Télécharger' link)."""
    link = f'<div class="action"><a class="btn-theme" href="{href}">Télécharger</a></div>' if href else ""
    return (
        '<li class="view-list-item"><div class="post-block"><div class="post-meta"><time datetime="00Z">'
        f'{posted}</time></div><div class="post-content"><div class="post-title"> {title} </div>{link}'
        "</div></div></li>"
    )


def cb_page(*entries, pager=""):
    return f'<html><div class="item-list"><ul>{"".join(entries)}</ul></div>{pager}</html>'


def test_cb_umoa_reads_each_subject_page_and_its_further_pages_and_leaves_out_reporting_templates():
    """Owner, 2026-12-10: catalogue only. Titles come from the entries (files may have 8.3 short names)."""
    query = "?title=&field_date_value=&field_type_de_circulaire_target_id=All"
    pager = (
        f'<nav class="pager"><ul><li><a href="{query}&page=0">1</a></li>'
        f'<li><a href="{query}&page=1">2</a></li></ul></nav>'
    )
    files = "/sites/default/files"
    site = Site(
        {
            SOURCES["cb-umoa"]["url"]: '<html><article><a href="cadre-institutionnel">Loi bancaire</a>'
            '<a href="circulaires">Circulaires de la Commission Bancaire</a>'
            '<a href="canevas-de-reporting">Canevas de reporting</a></article></html>',
            f"{CB}/fr/cadre-institutionnel": cb_page(
                cb_entry(
                    "10/08/2030",
                    "Loi Uniforme portant réglementation des kiosques (Nouvelle Loi)",
                    f"{files}/2030-08/Loi.pdf",
                ),
                cb_entry(
                    "20/01/2029",
                    "Annexe à la Convention régissant les kiosques",
                    f"{files}/2029-01/annexe.pdf",
                ),
                cb_entry("20/01/2029", "Tableau des kiosques", f"{files}/2029-01/tableau.xlsx"),
                cb_entry("20/01/2029", "Décision n°021-12-2029-CM-UMOA relative aux kiosques"),
            ),
            f"{CB}/fr/circulaires": cb_page(
                cb_entry(
                    "3/12/2030",
                    "Circulaire N° 011–2030/CB/CS relative aux kiosques",
                    f"{files}/2030-12/C011.pdf",
                ),
                cb_entry(
                    "15/12/2029", "Circulaire 02-2029 relative aux étals", f"{files}/2029-12/CIRCUL~1_5.PDF"
                ),
                pager=pager,
            ),
            f"{CB}/fr/circulaires{query}&page=1": cb_page(
                cb_entry(
                    "15/12/2029",
                    "Lettre-circulaire aux kiosques relative aux étals",
                    f"{files}/2029-12/L1.pdf",
                ),
                cb_entry(
                    "15/12/2029",
                    "Instruction n° 15 07 2030 RFE relative aux kiosques",
                    f"{files}/2029-12/I15.pdf",
                ),
                pager=pager,
            ),
        }
    )
    found = read("cb-umoa", site)
    assert not any("canevas" in u or "page=0" in u for u in site.asked)
    assert any("not read: reporting templates" in n for n in found.notes)
    got = {i["listed"]["title"]: (i["type"], i["listed"].get("number")) for i in found.items.values()}
    assert got == {
        "Loi Uniforme portant réglementation des kiosques (Nouvelle Loi)": ("law", None),
        "Annexe à la Convention régissant les kiosques": ("agreement", None),
        "Circulaire N° 011–2030/CB/CS relative aux kiosques": ("circular", "011-2030/CB/CS"),
        "Circulaire 02-2029 relative aux étals": ("circular", "02-2029"),
        "Lettre-circulaire aux kiosques relative aux étals": ("circular", None),
        "Instruction n° 15 07 2030 RFE relative aux kiosques": ("instructions", "15-07-2030"),
    }
    circular = found.items[f"{CB}{files}/2030-12/C011.pdf"]["listed"]
    assert circular["posted"] == "2030-12-03" and circular["year"] == 2030
    assert circular["enacting_body"] == "Commission Bancaire de l'UMOA"
    assert circular["section"] == "Circulaires de la Commission Bancaire"
    letter = found.items[f"{CB}{files}/2029-12/L1.pdf"]["listed"]
    assert letter["enacting_body"].startswith("Secrétariat Général")
    assert [x["reason"] for x in found.rejected] == ["a XLSX file, not a document format the fetch takes"]
    assert [(x["type"], x["reason"]) for x in found.without_file] == [("order", "the entry links no file")]
    assert found.cursor == {"subject_pages": 3, "pages_read": 3, "entries": 8}
    assert SOURCES["cb-umoa"]["fetch"] is False and SOURCES["gabac"]["fetch"] is False


def test_an_empty_cb_umoa_regulation_page_stops_the_source():
    with pytest.raises(engine.SourceStopped, match="no subject page"):
        read("cb-umoa", Site({SOURCES["cb-umoa"]["url"]: "<html><article></article></html>"}))


GABAC_FEED = f"{SOURCES['gabac']['url']}&_fields={r.GABAC_FIELDS}"


def gabac_media(id_, title, name, date="2030-03-05T10:00:00", size=1000):
    return {
        "id": id_,
        "date": date,
        "title": {"rendered": title},
        "source_url": f"https://gabac.org/wp-content/uploads/{date[:4]}/{date[5:7]}/{name}",
        "media_details": {"filesize": size},
    }


def test_gabac_keeps_legal_texts_by_title_and_leaves_out_reports_speeches_and_notices():
    first = [
        gabac_media(1, "Règlement N°04 30 CEMAC UMAC CM", "Reglement-N°04-30-CEMAC-UMAC-CM.pdf", size=12870),
        gabac_media(2, "Règlement N°02 30 CEMAC-UMAC-LBC-FT-Eng", "Reglement-N°02-30-Eng.pdf"),
        gabac_media(3, "Reglamento de la CEMAC sobre los kioscos", "Reglamento-kioscos.pdf"),
        gabac_media(4, "DEUXIEME RAPPORT DE SUIVI RENFORCE DES KIOSQUES", "RAPPORT.pdf"),
        gabac_media(5, "ALLOCUTION DU SP A L&rsquo;OCCASION DES KIOSQUES", "ALLOCUTION.pdf"),
    ]
    second = [
        gabac_media(
            6,
            "Acte_Additionnel_N°09_29_CEMAC-portant-création-des-kiosques",
            "Acte_Additionnel.pdf",
            "2029-03-28T10:00:00",
        ),
        gabac_media(7, "2-accord_GABAC_KIOSQUES_EN", "2-accord_GABAC_KIOSQUES_EN.pdf", "2029-03-28T10:00:00"),
        gabac_media(
            8, "Règlement N°3 Portant Manuel des kiosques", "Reglement-N°3-Manuel.pdf", "2029-03-20T10:00:00"
        ),
        gabac_media(
            9,
            "Règlement N°3 Portant Manuel des kiosques",
            "Reglement-N°3-Manuel-1.pdf",
            "2029-11-23T10:00:00",
        ),
        gabac_media(10, "Appel à candidature au poste de kiosquier", "Appel.pdf"),
    ]
    site = Site({f"{GABAC_FEED}&page=1": wp(first, pages=2), f"{GABAC_FEED}&page=2": wp(second, pages=2)})
    found = read("gabac", site)
    uploads = "https://gabac.org/wp-content/uploads"
    got = {i["listed"]["title"]: (i["type"], i["listed"]["language"]) for i in found.items.values()}
    assert got == {
        "Règlement N°04 30 CEMAC UMAC CM": ("regulation", "fr"),
        "Règlement N°02 30 CEMAC-UMAC-LBC-FT-Eng": ("regulation", "en"),
        "Acte_Additionnel_N°09_29_CEMAC-portant-création-des-kiosques": ("treaty", "fr"),
        "2-accord_GABAC_KIOSQUES_EN": ("agreement", "en"),
        "Règlement N°3 Portant Manuel des kiosques": ("regulation", "fr"),
    }
    regulation = found.items[f"{uploads}/2030/03/Reglement-N%C2%B004-30-CEMAC-UMAC-CM.pdf"]["listed"]
    assert regulation["year"] == 2030 and regulation["number"] == "04" and regulation["size_bytes"] == 12870
    again = found.items[f"{uploads}/2029/11/Reglement-N%C2%B03-Manuel-1.pdf"]["listed"]
    assert again["reupload_of"] == f"{uploads}/2029/03/Reglement-N%C2%B03-Manuel.pdf"
    assert [(x["language"], x["title"]) for x in found.without_file] == [
        ("es", "Reglamento de la CEMAC sobre los kioscos")
    ]
    assert sorted(x["title"][:10] for x in found.rejected) == ["ALLOCUTION", "Appel à ca", "DEUXIEME R"]
    assert found.cursor == {"media": 10, "kept": 6, "reuploads": 1}


# --- through the engine, and the wiring ------------------------------------------------------------


def test_a_catalogue_run_is_kept_and_read_again_without_the_site(tmp_path):
    country = replace(ohada.COUNTRY, staging=tmp_path)
    site = Site({SOURCES["oapi"]["url"]: OAPI_PAGE})
    first = engine.catalogue(country, "oapi", client=site, log=lambda m: None)
    assert first["outcome"] == "ok" and first["items"] == 2 and first["without_file"] == 2
    again = engine.reparse(country, "oapi", log=lambda m: None)
    assert again["items"] == 2 and again["outcome"].startswith("ok (read again")
    kept = json.loads((tmp_path / "catalogue" / "oapi.json").read_text())
    assert kept["publisher"].startswith("OAPI") and len(kept["without_file"]) == 2


def test_the_country_is_wired_to_every_source_and_every_kind_maps():
    assert set(ohada.COUNTRY.readers) == set(SOURCES) and ohada.COUNTRY.code == "ohada"
    bodies = ("OHADA", "BCEAO", "CIMA", "OAPI", "UEMOA", "Commission Bancaire de l'UMOA", "GABAC")
    for source in SOURCES.values():
        assert source["wave"] in (1, 2, 3) and source["robots"] and source["terms"]
        # wave 3 (banking and fintech): catalogue only until the owner approves the kept lists (2026-12-10)
        assert source["wave"] != 3 or source["fetch"] is False
        assert source["cadence"] in ("weekly", "monthly") and set(source["kinds"]) <= set(ohada.TYPES)
        assert source["publisher"].startswith(bodies)
        assert not any(
            "ohada.com" in h or "cima-afrique.net" in h for h in source["hosts"] + source["file_hosts"]
        )
    assert [s for s, m in SOURCES.items() if m.get("held")] == ["ccja-decisions"]
    assert [kind for kind in ohada.TYPES if kinds.record_kind("ohada", kind) is None] == []
