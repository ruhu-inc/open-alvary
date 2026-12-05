"""The Department of Justice and Constitutional Development: the Constitution as amended, one PDF per
official language (the 2026 thirtieth-anniversary edition), read from its static "Translations" page;
the English text by chapter on the same page is kept beside the English file (not fetched). The index
page gives the signing, promulgation and commencement dates."""

import re
from urllib.parse import urljoin

from ingestion.catalogue_engine import _soup, clean, file_name, fragment, on_path, to_date

from .languages import code_of, name_of

PDF_PAGE = "https://www.justice.gov.za/constitution/pdf.html"
INDEX_PAGE = "https://www.justice.gov.za/constitution/index.html"
HOSTS = {"www.justice.gov.za"}
TITLE = "Constitution of the Republic of South Africa, 1996"


def index_dates(soup) -> dict:
    """'Signed on 10 Dec 1996. Date of Promulgation: 18 Dec, 1996. Date of Commencement: 4 Feb, 1997.'"""
    text = clean(soup.get_text(" "))
    out = {}
    for key, pattern in (
        ("signed", r"Signed on\s+([^.]+)\."),
        ("promulgated", r"Date of Promulgation:\s*([^.]+)\."),
        ("commencement", r"Date of Commencement:\s*([^.]+)\."),
    ):
        if m := re.search(pattern, text, re.I):
            out[f"{key}_as_listed"] = clean(m.group(1))
            out[key] = to_date(m.group(1))
    return out


def read_constitution(client, found, state: dict, log=print, budget=None) -> None:
    dates = index_dates(_soup(client.get(INDEX_PAGE)))
    soup = _soup(client.get(PDF_PAGE))
    text = clean(soup.get_text(" "))
    edition = {}
    if m := re.search(r"Latest ame\w*ment:\s*(.+?Act[^.]*?\d{4})", text, re.I):
        edition["latest_amendment_as_listed"] = clean(m.group(1))
    if m := re.search(r"Text as\s+([A-Za-z]+,\s*\d{1,2}\s+[A-Za-z]+,?\s*\d{4})", text):
        edition["text_as_at_as_listed"] = m.group(1)
        edition["text_as_at"] = to_date(m.group(1))
    languages, chapters = [], []
    for a in soup.select("a[href]"):
        href, label = a["href"].strip(), clean(a.get_text(" "))
        if not href.lower().endswith(".pdf"):
            continue
        url = urljoin(PDF_PAGE, href)
        code = code_of(label)
        if code and "/docs/" in url:
            languages.append((url, code, label, a))
        else:
            chapters.append((url, label, a))
    chapter_urls = [url for url, _, _ in chapters if not on_path(url, HOSTS, r"^/constitution/.+\.pdf$")]
    if not languages:
        found.complete = False
        found.notes.append("the Translations page linked no language files")
    for url, code, label, a in languages:
        why = on_path(url, HOSTS, r"^/constitution/docs/.+\.pdf$")
        if why:
            found.reject(why, url=url, title=label)
            continue
        found.add(
            url,
            "constitution",
            {
                "title": f"{TITLE} ({name_of(code)})",
                "short_title": TITLE,
                "year": 1996,
                "language": code,
                "language_name": name_of(code),
                "link_text": label,
                "version": "as amended (consolidated)",
                "edition": "30th anniversary edition, 2026" if "30y" in url else None,
                "file_name": file_name(url),
                **edition,
                **dates,
            },
            raw=fragment(a),
            listing_url=PDF_PAGE,
            alternates=chapter_urls if code == "en" else None,
        )
    found.notes.append(
        f"{len(languages)} language files; {len(chapter_urls)} English chapter files kept beside the English "
        "file (not fetched)"
    )
    found.cursor = {"languages": len(languages), "chapter_files": len(chapter_urls)}
