"""The South African Reserve Bank and its Prudential Authority: directives, guidance notes and notices,
circulars, prudential and joint standards, and exchange control circulars.

The site's publication lists are built in the browser from its publication search
(/bin/sarb/solr/searchForPublication), one tag a list: each record gives a title, a publishing date and
its detail page, never the file. So each kept record's detail page is read for its own files (under
/content/dam/sarb/, which robots.txt allows for PDFs and Word files only). A tag the search does not
know answers with the whole site (6,789 records on 2026-12-08), so a list whose total is past
TAG_LIMIT stops the source rather than cataloguing the site. Market data, reports, presentations,
memoranda of understanding, consultation papers and drafts are left out, with the reason."""

import re
from urllib.parse import quote, urlencode, urljoin

from ingestion.catalogue_engine import (
    Failures,
    SourceStopped,
    _json,
    _ok,
    _soup,
    clean,
    file_name,
    on_path,
    sane_title,
    to_date,
    year_in,
)

SARB = "https://www.resbank.co.za"
HOSTS = {"www.resbank.co.za"}
SEARCH = f"{SARB}/bin/sarb/solr/searchForPublication"
ROWS = 100
TAG_LIMIT = 1500

# (tag under SARB:Publications/, the kind its records are unless the title says otherwise, whether the
# list mixes instruments with other publications: then only titles naming an instrument are kept)
LISTS = (
    ("prudential-authority/pa-deposit-takers/banks-directives", "directive", False),
    ("prudential-authority/pa-deposit-takers/insurers-directive", "directive", False),
    (
        "prudential-authority/pa-deposit-takers/co-operative-financial-institutions-directive",
        "directive",
        False,
    ),
    ("prudential-authority/pa-deposit-takers/banks-guidance-notes", "guideline", False),
    ("prudential-authority/pa-deposit-takers/co-operative-banks-guidance-notes", "guideline", False),
    (
        "prudential-authority/pa-deposit-takers/co-operative-financial-institutions-guidance-notes",
        "guideline",
        False,
    ),
    ("prudential-authority/pa-deposit-takers/banks-circulars", "circular", False),
    ("prudential-authority/pa-deposit-takers/mutual-banks-circulars", "circular", False),
    ("prudential-authority/pa-deposit-takers/banks-regulations", "regulation", True),
    ("prudential-authority/pa-resolution-authority/prudential-standards", "regulation", True),
    ("prudential-authority/pa-financial-market-infrastructure", "guideline", True),
    ("prudential-authority/pa-financial-sector-regulation", "regulation", True),
    ("prudential-authority/pa-insurers", "guideline", True),
    ("circulars/exchange-control-circulars", "circular", False),
)

NOT_LAW = re.compile(
    r"risk[- ]free rates?|equity[- ]symmetric|industry experience|sector risk assessment|presentation"
    r"|\breport\b|thematic review|statistics|\breturns?\b|memorandum of understanding|\bMOU\b"
    r"|regulatory strategy|comment template|statement of expected impact|invitation for submissions"
    r"|a safer financial sector|policies and\s+framework|\.zip\b",
    re.I,
)
DRAFT = re.compile(r"\bdraft\b|consultation|for comment", re.I)
INSTRUMENT = re.compile(
    r"\bdirective\b|guidance not(?:e|ice)|\bstandards?\b|\bcircular\b|communication\b|\bregulations?\b"
    r"|\bdetermination|\bnotice\b|\bAct\s+\d+\s+of\s+\d{4}",
    re.I,
)


def kind_of(title: str, default: str) -> tuple[str, str | None]:
    """The kind a title names, and the instrument as the Prudential Authority calls it."""
    for pattern, kind, instrument in (
        (r"\bdirective\b|^\W*(?:MB\s*)?I?D\s?\d", "directive", "directive"),
        (r"guidance not(?:e|ice)|^\W*G\s?\d", "guideline", "guidance note"),
        (r"\bcircular\b|^\W*(?:MB\s*)?C\s?\d", "circular", "circular"),
        (r"prudential standard|joint standard|\bstandards?\b", "regulation", "prudential standard"),
        (r"communication\b", "guideline", "communication"),
        (r"\bregulations?\b", "regulation", None),
        (r"\bAct\s+\d+\s+of\s+\d{4}", "act", None),
    ):
        if re.search(pattern, title, re.I):
            return kind, instrument
    return default, None


def search_url(tag: str, start: int) -> str:
    query = {
        "operator": "OR",
        "tagsListAuthored": f"SARB:Publications/{tag}",
        "childTagSelected": "",
        "parentTag": "",
        "rows": ROWS,
        "start": start,
        "year": "",
        "sort": "publishDate_desc",
    }
    return f"{SEARCH}?{urlencode(query, safe=':/')}"


def read_sarb(client, found, state: dict, log=print, budget=None) -> None:
    records: dict[str, dict] = {}
    for tag, default, mixed in LISTS:
        start, total = 0, None
        while total is None or start < total:
            url = search_url(tag, start)
            body = _json(_ok(client.get(url)))
            total = int(body.get("total") or 0)
            if total > TAG_LIMIT:
                raise SourceStopped(
                    f"the search answered {total} records for {tag}: not a list the site knows (it changed)"
                )
            docs = body.get("solrDocumentList") or []
            if not docs:
                break
            for doc in docs:
                record = entry(found, doc, tag, default, mixed, url)
                if record and record["link"] not in records:
                    records[record["link"]] = record
            start += len(docs)
        log(f"sarb: {tag}: {total} listed")
    failures = Failures()
    for record in records.values():
        answer = client.get(record["link"])
        if answer.status != 200:
            found.reject(
                f"the detail page answered HTTP {answer.status}", url=record["link"], title=record["title"]
            )
            failures.failed(f"HTTP {answer.status} at {record['link']}")
            continue
        failures.ok()
        files(found, _soup(answer), record)
    found.cursor = {"records": len(records), "lists": len(LISTS)}


def entry(found, doc: dict, tag: str, default: str, mixed: bool, listing_url: str) -> dict | None:
    """A search record, judged on its title before its detail page is read: None when it is left out."""
    title = clean(doc.get("title"))
    link = urljoin(SARB, quote(doc.get("url") or "", safe="/%-._~"))
    what = {"url": link, "title": title, "list": tag}
    why = on_path(link, HOSTS, r"^/en/home/publications/publication-detail-pages/") or sane_title(title)
    if why:
        found.reject(why, **what)
        return None
    if NOT_LAW.search(title):
        found.reject("not a legal instrument (market data, report, presentation, MOU or template)", **what)
        return None
    if DRAFT.search(title):
        found.reject("a draft or consultation, not an instrument in force", **what)
        return None
    if mixed and not INSTRUMENT.search(title):
        found.reject("a list of mixed publications: the title names no instrument", **what)
        return None
    kind, instrument = kind_of(title, default)
    posted = to_date(re.sub(r",\s*\d{1,2}:\d\d:\d\d\s*[AP]M$", "", doc.get("publishDate") or ""))
    return {
        "link": link,
        "title": title,
        "kind": kind,
        "listed": {
            "title": title,
            "instrument": instrument,
            "year": year_in(title) or (int(posted[:4]) if posted else None),
            "posted": posted,
            "posted_as_listed": doc.get("publishDate"),
            "description": clean(doc.get("description"))[:2000] or None,
            "categories": clean(doc.get("categories")) or None,
            "list": tag,
        },
        "raw": {k: v for k, v in doc.items() if k != "description"},
        "listing_url": listing_url,
    }


def files(found, soup, record: dict) -> None:
    """The detail page's own files: its links under /content/dam/sarb/ to a PDF or Word file."""
    urls = []
    for a in soup.find_all("a", href=True):
        url = urljoin(record["link"], a["href"].strip())
        if "/content/dam/sarb/" in url and re.search(r"\.(?:pdf|docx?)$", url, re.I) and url not in urls:
            urls.append(url)
    if not urls:
        found.no_file(
            record["kind"],
            record["listed"],
            "the detail page links no PDF or Word file",
            record_url=record["link"],
            listing_url=record["listing_url"],
        )
        return
    for url in urls:
        why = on_path(url, HOSTS, r"^/content/dam/sarb/.+\.(?:pdf|docx?)$")
        if why:
            found.reject(why, url=url, title=record["title"], record_url=record["link"])
            continue
        found.add(
            url,
            record["kind"],
            {**record["listed"], "file_name": file_name(url)},
            raw=record["raw"],
            listing_url=record["listing_url"],
            record_url=record["link"],
        )
