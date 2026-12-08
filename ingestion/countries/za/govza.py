"""gov.za (GCIS): the Acts list, the Constitution pages and the notices list, read politely.

The lists are server-rendered Drupal tables of 30 rows a page (?page=N). A row gives the title (an Act's
with its language pair), and in its slots the Act number, the Gazette number (G), the Regulation Gazette
number (RG), the notice ("Government Notice GoN 7345"), a comment deadline and the file size; the date
column is the document's date. The rows carry no file link: each document's own record page holds its
file(s) in a "Files" table, the Act number and, for Acts, a summary of the long title, the commencement
and "Amended by …" lines. So a record page is read only where the ledger does not already hold its
file from an earlier run with the same row (the row unchanged): a weekly check then costs the listing
pages and the new or changed rows' record pages, not one request per document. What a run knew before
it began is kept with it (state "known_record_pages"), so `reparse` reads exactly what the run read.
"""

import os
import re
from urllib.parse import urljoin, urlsplit

from ingestion import polite
from ingestion.catalogue_engine import (
    Failures,
    SourceStopped,
    _soup,
    clean,
    file_name,
    fragment,
    on_path,
    sane_title,
    to_date,
)

from .languages import language_pair, without_pair

BASE = "https://www.gov.za"
HOSTS = {"www.gov.za"}
FILE_PATH = r"^/sites/default/files/"
# A record page: any page of the site (most under /documents/, some at the root), robots.txt aside.
RECORD_PATH = r"^/(?!sites/|search/|admin/|user/|core/|profiles/)[^?]+$"
DOCUMENT = re.compile(r"\.(pdf|docx?|rtf)$", re.I)
ACTS = f"{BASE}/documents/acts"
NOTICES = f"{BASE}/documents/notices"
CONSTITUTION = f"{BASE}/documents/constitution/constitution-republic-south-africa-04-feb-1997"
AMENDMENTS = f"{BASE}/documents/constitution-amendments"
WAVE1_FROM = "2020-01-01"  # notices: wave 1 is national regulations 2020-2026

# Base texts made before 2020 whose later amendments the notices list holds, seeded by their gov.za files
# (owner, 2026-12-08, banking and fintech survey: the window starts in 2020 by design, so the regulations
# they amend were missing). Each answered HEAD 200 application/pdf that day.
NOTICE_SEEDS = (
    {
        "url": f"{BASE}/sites/default/files/gcis_document/201409/28864.pdf",
        "type": "regulation",
        "listed": {
            "title": "National Credit Regulations, 2006",
            "number": "GN R489",
            "gazette": "Government Gazette 28864",
            "parent_act": "National Credit Act 34 of 2005",
            "year": 2006,
            "size_bytes": 5276329,
        },
    },
    {
        "url": f"{BASE}/sites/default/files/gcis_document/202210/47334gen1350.pdf",
        "type": "notice",
        "listed": {
            "title": "Declaration of a crypto asset as a financial product under the Financial Advisory and "
            "Intermediary Services Act, 2002",
            "number": "General Notice 1350 of 2022",
            "gazette": "Government Gazette 47334",
            "parent_act": "Financial Advisory and Intermediary Services Act 37 of 2002",
            "year": 2022,
            "size_bytes": 103937,
            "seed_note": "in the notices list as a notice recorded without its file (wave 1 reads record "
            "pages for regulations and rules only)",
        },
    },
)
# Record pages read in one run (the rest in later runs, newest first): gov.za answered about one request
# every 20 seconds on 2026-12-05, with 502s, so a run that read all of them would take a day.
RECORD_PAGES_PER_RUN = 300
# What stops a source: the listing's rows read so far are still recorded, then the stop is raised.
STOPS = (polite.Refused, polite.Unreachable, polite.Disallowed, polite.OffHost)

ACT_NUMBER = re.compile(r"\bAct\s+(?:No\.?\s*)?(\d+[A-Z]?)\s+of\s+((?:18|19|20)\d\d)\b", re.I)
SLOT_ACT = re.compile(r"^(?:Act\s+)?(\d+[A-Z]?)\s+of\s+((?:18|19|20)\d\d)$", re.I)
SLOT_GAZETTE = re.compile(r"^G\s*(\d+)$")
SLOT_RG = re.compile(r"^RG\s*(\d+)$")
SLOT_NOTICE = re.compile(
    r"^(Government Notice|General Notice|Board Notice|Proclamation|Warrant)?\s*(GoN|GeN|BN|P|W)\s*([A-Z]?\s?\d+[A-Za-z]?)$"
)
SLOT_SIZE = re.compile(r"File Size:\s*([\d.,]+)\s*(bytes|B|KB|MB|GB)", re.I)
SIZE = re.compile(r"^([\d.,]+)\s*(bytes|B|KB|MB|GB)$", re.I)
NOTICE_KINDS = {
    "GoN": "Government Notice",
    "GeN": "General Notice",
    "BN": "Board Notice",
    "P": "Proclamation",
    "W": "Warrant",
}
BOILERPLATE = re.compile(
    r"^The Government Gazette is published on the Government Printing Works'? website", re.I
)


def size_bytes(number: str, unit: str) -> int | None:
    """'278.69', 'KB' -> 285379: the listing's rounded size in bytes (1 KB = 1,024 bytes)."""
    try:
        value = float(number.replace(",", ""))
    except ValueError:
        return None
    return round(value * {"b": 1, "bytes": 1, "kb": 1024, "mb": 1024**2, "gb": 1024**3}[unit.lower()])


def act_type(title: str) -> str:
    t = title.lower()
    if re.search(r"\bconstitution\b", t) and re.search(r"\bamendment\b", t):
        return "constitutional_amendment"
    if re.search(r"\bconstitution\b", t):
        return "constitution"
    return "act"


# --- a list page ------------------------------------------------------------------------------------


def last_page(soup) -> int:
    """The last page number the pager links to (0 when there is no pager)."""
    numbers = [
        int(m.group(1)) for a in soup.select("a[href]") if (m := re.search(r"[?&]page=(\d+)", a["href"]))
    ]
    return max(numbers, default=0)


def rows(soup, page_url: str) -> list[dict]:
    """The rows of a gov.za list page: title, record page, each slot classified, the date, the row HTML."""
    out = []
    for tr in soup.select("tr"):
        link = tr.select_one(".gazettetitle a[href]")
        if not link:
            continue
        href = urljoin(page_url, link["href"].strip()).replace(" ", "%20")
        row: dict = {"title": clean(link.get_text(" ")), "record_page": href, "html": fragment(tr)}
        if re.match(FILE_PATH, urlsplit(href).path):  # a row that links its file itself: no record page
            row["file"], row["record_page"] = href, None
        when = tr.select_one("td.views-field-field-gcisdoc-document-date time")
        if when is not None:
            row["document_date"] = to_date((when.get("datetime") or "")[:10]) or to_date(when.get_text(" "))
            row["document_date_as_listed"] = clean(when.get_text(" "))
        for slot in tr.select(".gazetteheader .gazette-result"):
            text = clean(slot.get_text(" ")).lstrip("|").strip()
            if not text:
                continue
            if m := SLOT_ACT.match(text):
                row["act_number"], row["act_year"] = m.group(1), int(m.group(2))
            elif m := SLOT_GAZETTE.match(text):
                row["gazette_number"] = m.group(1)
            elif m := SLOT_RG.match(text):
                row["rg_number"] = m.group(1)
            elif m := SLOT_NOTICE.match(text):
                row["notice_kind"] = m.group(2)
                row["notice_number"] = m.group(3).replace(" ", "")
                row["notice_as_listed"] = text
            elif m := SLOT_SIZE.search(text):
                row["size_as_listed"] = f"{m.group(1)} {m.group(2)}"
                row["size_bytes"] = size_bytes(m.group(1), m.group(2))
            elif text.lower().startswith("- comment by") or text.lower().startswith("comment by"):
                deadline = slot.select_one("time")
                row["comment_by"] = (
                    to_date((deadline.get("datetime") or "")[:10]) if deadline is not None else None
                ) or to_date(text.split("by", 1)[-1])
                row["comment_by_as_listed"] = text.lstrip("- ").strip()
            else:
                row.setdefault("slots_unread", []).append(text)
        out.append(row)
    return out


def row_details(row: dict) -> dict:
    """What a row gives toward a document's details (the record page's are added beside them)."""
    title = row["title"]
    listed = {
        "title": title,
        "gazette_number": row.get("gazette_number"),
        "rg_number": row.get("rg_number"),
        "notice_kind": row.get("notice_kind"),
        "notice_kind_name": NOTICE_KINDS.get(row.get("notice_kind") or ""),
        "notice_number": row.get("notice_number"),
        "notice_as_listed": row.get("notice_as_listed"),
        "document_date": row.get("document_date"),
        "document_date_as_listed": row.get("document_date_as_listed"),
        "size_as_listed": row.get("size_as_listed"),
        "size_bytes": row.get("size_bytes"),
        "size_is_rounded": True if row.get("size_bytes") else None,
        "comment_by": row.get("comment_by"),
        "comment_by_as_listed": row.get("comment_by_as_listed"),
        "slots_unread": row.get("slots_unread"),
    }
    return listed


def act_details(row: dict) -> dict:
    """An Act row's details: its number and year (from the slot, else the title), language pair,
    short title and whether gov.za marks it repealed."""
    title = row["title"]
    listed = row_details(row)
    number, year = row.get("act_number"), row.get("act_year")
    match = ACT_NUMBER.search(title)
    if match and not number:
        number, year = match.group(1), int(match.group(2))
    listed.update(
        {
            "short_title": without_pair(title),
            "act_number": number,
            "year": year,
            "citation": f"Act {number} of {year}" if number and year else None,
            "repealed_as_listed": True if re.search(r"\[\s*repealed\s*\]", title, re.I) else None,
            **language_pair(title),
        }
    )
    if match and row.get("act_number") and (match.group(1), int(match.group(2))) != (number, year):
        listed["title_number_differs"] = f"Act {match.group(1)} of {match.group(2)}"
    return listed


# --- a record page ----------------------------------------------------------------------------------


def record_page(soup, page_url: str) -> tuple[dict, list[dict], str | None]:
    """A record page's details (Act number, long-title summary, commencement, amendments, other
    sections), its files (address, name, stated size) and the HTML of those fields."""
    details: dict = {}
    number = soup.select_one("div.field--name-field-gcisdoc-act-number")
    if number is not None:
        details["act_number_as_listed"] = clean(number.get_text(" "))
        if m := SLOT_ACT.match(details["act_number_as_listed"]):
            details["act_number"], details["year"] = m.group(1), int(m.group(2))
    body = soup.select_one("div.field--name-body")
    if body is not None:
        sections: dict[str, list] = {"": []}
        heading = ""
        for child in body.children:
            name = getattr(child, "name", None)
            if name in ("h2", "h3", "h4"):
                heading = clean(child.get_text(" "))
                sections.setdefault(heading, [])
            elif name:
                sections[heading].append(child)
        summary = " ".join(clean(c.get_text(" ")) for c in sections.pop("", []))
        if summary and not BOILERPLATE.match(summary):
            details["summary"] = summary[:4000]
        for heading, parts in sections.items():
            text = " ".join(clean(c.get_text(" ")) for c in parts)
            if heading.lower() == "commencement":
                details["commencement_as_listed"] = text
                lead = re.split(r"\(", text, maxsplit=1)[0].strip()
                details["commencement"] = to_date(lead)
                if m := re.search(r"\(Gazette\s+(\d+)\s+of\s+([^)]+)\)", text, re.I):
                    details["commencement_gazette"] = m.group(1)
                    details["commencement_gazette_date"] = to_date(m.group(2))
            elif heading.lower() in ("amendments", "amendment", "repeal", "repeals"):
                for li in (li for part in parts for li in part.find_all("li")):
                    line = clean(li.get_text(" "))
                    link = li.find("a", href=True)
                    if m := re.match(r"^(Amended|Repealed)\s+by\s+(.+)$", line, re.I):
                        key = "amended_by" if m.group(1).lower() == "amended" else "repealed_by"
                        details.setdefault(key, []).append(
                            {
                                "title": m.group(2),
                                "record_page": urljoin(page_url, link["href"]) if link else None,
                            }
                        )
                    else:
                        details.setdefault("amendment_notes", []).append(line)
                for a in (a for part in parts for a in part.find_all("a", href=True)):
                    if "saflii.org" in (urlsplit(a["href"]).hostname or ""):
                        details["consolidation_elsewhere"] = a["href"]  # non-official; never a text source
            elif text:
                details.setdefault("sections", {})[heading] = text[:2000]
    files = []
    table = soup.select_one("div.field--name-field-gcisdoc-files")
    for tr in table.select("tr") if table is not None else []:
        link = tr.select_one("a[href]")
        if not link:
            continue
        cells = tr.find_all("td")
        size_text = clean(cells[-1].get_text(" ")) if len(cells) > 1 else ""
        size = SIZE.match(size_text)
        files.append(
            {
                "url": urljoin(page_url, link["href"].strip()).replace(" ", "%20"),
                "name": clean(link.get_text(" ")),
                "size_as_listed": size_text or None,
                "size_bytes": size_bytes(size.group(1), size.group(2)) if size else None,
            }
        )
    raw = "".join(filter(None, (fragment(number), fragment(body), fragment(table))))
    return details, files, raw or None


# --- what the ledger already holds -------------------------------------------------------------------


def record_pages_in(ledger, source_id: str) -> dict:
    """The ledger's items of a source by record page: what each record page gave (its files and
    details), so a row that has not changed need not have its record page read again."""
    known: dict[str, list] = {}
    for record in ledger.data["items"].values():
        if record.get("source") != source_id or not record.get("record_url"):
            continue
        listed = record.get("listed") or {}
        raw = record.get("listed_raw") or {}
        known.setdefault(record["record_url"], []).append(
            {
                "url": record["url"],
                "type": record.get("type"),
                "row": {k: v for k, v in listed.items() if k not in ("record_page", "file")},
                "record_page": listed.get("record_page"),
                "file": listed.get("file"),
                "record_raw": raw.get("record") if isinstance(raw, dict) else None,
            }
        )
    return known


def known_pages(source_id: str) -> dict:
    from ingestion.countries.za import COUNTRY

    return record_pages_in(COUNTRY.ledger(), source_id)


# What only the row gives: when these are as the ledger holds them, the record page is not read again.
SIGNATURE = (
    "title",
    "gazette_number",
    "rg_number",
    "notice_kind",
    "notice_number",
    "document_date",
    "size_as_listed",
    "comment_by",
)


def signature(listed: dict) -> dict:
    return {k: listed.get(k) or None for k in SIGNATURE}


class RecordPages:
    """A source's record pages, read only where the ledger does not hold them for an unchanged row."""

    def __init__(self, client, found, state: dict, log=print, budget=None):
        self.client, self.found, self.log = client, found, log
        if "known_record_pages" not in state:
            state["known_record_pages"] = known_pages(found.source)
        self.known = state["known_record_pages"]
        self.cap = state.setdefault("record_pages_per_run", budget or RECORD_PAGES_PER_RUN)
        # A run may read only the record pages of documents dated before a year (owner, 2026-12-06:
        # South Africa's Acts before 1994, wave 2, ahead of the newer rows). Kept in the run's state, so
        # `reparse` reads exactly what the run read.
        before = os.environ.get("ALVARY_ZA_RECORD_PAGES_BEFORE")
        self.before = state.setdefault("record_pages_before", int(before) if before else None)
        self.failures = Failures()
        self.read = self.reused = self.deferred = 0
        self.halt: str | None = None  # set when the source stopped: no more requests

    def files(self, row: dict, listed: dict) -> tuple[dict, list[dict], str | None] | str | None:
        """(record details, files, record HTML) for a row: from the ledger when its row is unchanged,
        else from the record page; why it was not read this run (a string); None when it was rejected."""
        if row.get("file"):
            file = {
                "url": row["file"],
                "name": file_name(row["file"]),
                "size_as_listed": listed.get("size_as_listed"),
            }
            return {}, [{**file, "size_bytes": listed.get("size_bytes")}], None
        held = self.known.get(row["record_page"]) or []
        if held and all(signature(h.get("row") or {}) == signature(listed) and h.get("file") for h in held):
            self.reused += 1
            return held[0].get("record_page") or {}, [h["file"] for h in held], held[0].get("record_raw")
        why = on_path(row["record_page"], HOSTS, RECORD_PATH)
        if why:
            self.found.reject(why, url=row["record_page"], title=row["title"])
            return None
        if self.halt:
            self.deferred += 1
            return self.halt
        if self.before and not (isinstance(listed.get("year"), int) and listed["year"] < self.before):
            self.deferred += 1
            return f"record page not read: this run reads only documents before {self.before}"
        if self.read >= self.cap:
            self.deferred += 1
            return f"record page not yet read: {self.cap} a run, newest first; a later run reads it"
        answer = self.client.get(row["record_page"])
        if answer.status != 200:
            self.found.reject(f"record page HTTP {answer.status}", url=row["record_page"], title=row["title"])
            self.failures.failed(f"HTTP {answer.status} at {row['record_page']}")
            return None
        self.failures.ok()
        self.read += 1
        return record_page(_soup(answer), answer.final_url)

    def note(self) -> None:
        self.found.notes.append(
            f"record pages: {self.read} read, {self.reused} taken from the ledger (row unchanged), "
            f"{self.deferred} not read this run (listed without their files)"
        )
        if self.deferred:
            self.found.complete = False

    def stopped(self, error: Exception) -> None:
        self.halt = f"record page not read: the source stopped ({type(error).__name__}: {error})"


def each_row(pages: RecordPages, collected: list, handle) -> Exception | None:
    """Every collected row handled in listing order; when the site stops answering, the rest are
    recorded from the listing alone (no more requests) and the stop is returned to be raised."""
    error = None
    for row, listing_url in collected:
        try:
            handle(row, listing_url)
        except STOPS as stop:
            error = error or stop
            pages.stopped(stop)
            handle(row, listing_url)
    return error


def read_list(client, found, pages: RecordPages, base: str, log, name: str, until=None) -> tuple:
    """Every page of a gov.za list from page 0 (or until `until` says a page ends it): the rows in
    listing order, the pages read, the last page, whether `until` ended it, and a stop if one came."""
    collected, page, last, ended = [], 0, 0, False
    try:
        while page <= last:
            url = f"{base}?page={page}"
            soup = _soup(client.get(url))
            last = max(last, last_page(soup))
            found_rows = rows(soup, url)
            if not found_rows:
                found.complete = False
                found.notes.append(f"page {page} of {last} listed no rows; the listing ends there")
                break
            if until and until(found_rows):
                ended = True
                break
            collected.extend((row, url) for row in found_rows)
            if page % 10 == 0:
                log(f"{name}: page {page} of {last}; {len(collected)} rows")
            page += 1
    except (*STOPS, SourceStopped) as stop:
        pages.stopped(stop)
        found.notes.append(f"the listing stopped at page {page}: {stop}; the rows read before it are kept")
        return collected, page, last, ended, stop
    return collected, page, last, ended, None


def add_files(found, kind: str, listed: dict, row: dict, record, listing_url: str) -> int:
    """Each file of a record page as an item (its listing row and record page beside it)."""
    details, files, record_raw = record
    if not files:
        found.no_file(kind, listed, "the record page lists no file", record_url=row.get("record_page"))
        return 0
    added = 0
    for n, f in enumerate(files, 1):
        why = on_path(f["url"], HOSTS, FILE_PATH)
        if why:
            found.reject(why, url=f["url"], title=row["title"], record_url=row.get("record_page"))
            continue
        if not DOCUMENT.search(urlsplit(f["url"]).path):
            found.reject("not a document format the fetch takes", url=f["url"], title=row["title"])
            continue
        file = {**f, "name": f.get("name") or file_name(f["url"])}
        if len(files) > 1:
            file["part"], file["parts"] = n, len(files)
        found.add(
            f["url"],
            kind,
            {**listed, "record_page": details, "file": file},
            raw={"row": row["html"], "record": record_raw},
            listing_url=listing_url,
            record_url=row.get("record_page"),
        )
        added += 1
    return added


# --- Acts ---------------------------------------------------------------------------------------------


def read_acts(client, found, state: dict, log=print, budget=None) -> None:
    """Every page of the Acts list (1910-2026) first; then each row's record page where the ledger
    lacks it, newest first, up to the run's share; the other rows listed without their files."""
    pages = RecordPages(client, found, state, log, budget)
    collected, page, last, _, stop = read_list(client, found, pages, ACTS, log, "govza-acts")
    stop = each_row(pages, collected, lambda row, url: act_row(found, pages, row, url)) or stop
    pages.note()
    found.cursor = {"pages_read": page, "last_page": last, "rows": len(collected)}
    if stop:
        raise stop


def act_row(found, pages: RecordPages, row: dict, listing_url: str) -> None:
    why = sane_title(row["title"])
    if why:
        found.reject(why, title=row["title"], record_url=row["record_page"])
        return
    listed = act_details(row)
    record = pages.files(row, listed)
    if record is None:
        return
    if isinstance(record, str):
        found.no_file(
            act_type(row["title"]), listed, record, record_url=row["record_page"], listing_url=listing_url
        )
        return
    details = record[0]
    if not listed.get("act_number") and details.get("act_number"):
        listed["act_number"], listed["year"] = details["act_number"], details["year"]
        listed["citation"] = f"Act {details['act_number']} of {details['year']}"
    add_files(found, act_type(row["title"]), listed, row, record, listing_url)


# --- the Constitution ----------------------------------------------------------------------------------


def read_constitution(client, found, state: dict, log=print, budget=None) -> None:
    """The Constitution page (the 1996 text's printable file, the previous constitutions' record
    pages) and the amendments list, each amendment's record page where the ledger lacks it."""
    pages = RecordPages(client, found, state, log)
    soup = _soup(client.get(CONSTITUTION))
    body = soup.select_one("div.field--name-body")
    intro = clean(body.find("p").get_text(" ")) if body is not None and body.find("p") else None
    for a in body.select("a[href]") if body is not None else []:
        href, text = a["href"].strip(), clean(a.get_text(" "))
        url = urljoin(CONSTITUTION, href)
        if not urlsplit(url).hostname or urlsplit(url).hostname.lower() not in HOSTS:
            if re.search(r"\bconstitution\b", text, re.I):  # a link to a text of it, not elsewhere
                found.reject(
                    "off the source's hosts (or a malformed address)",
                    url=href,
                    title=text,
                    listing_url=CONSTITUTION,
                )
            continue
        path = urlsplit(url).path
        if re.match(FILE_PATH, path) and DOCUMENT.search(path):
            found.add(
                url,
                "constitution",
                {
                    "title": "Constitution of the Republic of South Africa, 1996",
                    "link_text": text,
                    "year": 1996,
                    "page_says": intro,
                    "file": {"name": file_name(url)},
                },
                raw=fragment(a),
                listing_url=CONSTITUTION,
            )
        elif "/documents/constitution/" in path and path != urlsplit(CONSTITUTION).path:
            row = {"title": text, "record_page": url, "html": fragment(a)}
            listed = {"title": text, "link_text": text, "previous_constitution": True}
            if m := re.search(r"\b((?:18|19|20)\d\d)\b", text):
                listed["year"] = int(m.group(1))
            record = pages.files(row, listed)
            if isinstance(record, str):
                found.no_file("constitution", listed, record, record_url=url, listing_url=CONSTITUTION)
            elif record is not None:
                details = record[0]
                if details.get("act_number"):
                    listed.update(
                        act_number=details["act_number"],
                        year=details["year"],
                        citation=f"Act {details['act_number']} of {details['year']}",
                    )
                add_files(found, "constitution", listed, row, record, CONSTITUTION)
    page, last = 0, 0
    while page <= last:
        url = f"{AMENDMENTS}?page={page}"
        soup = _soup(client.get(url))
        last = max(last, last_page(soup))
        for row in rows(soup, url):
            if not re.search(r"\bconstitution\b", row["title"], re.I):
                found.reject(
                    "not a constitutional amendment (misfiled on the amendments list)",
                    title=row["title"],
                    record_url=row["record_page"],
                    listing_url=url,
                )
                continue
            act_row(found, pages, row, url)
        page += 1
    pages.note()
    found.cursor = {"amendment_pages": page}


# --- notices --------------------------------------------------------------------------------------------

DRAFT = re.compile(r"\bdraft\b|\bkonsep\b|\bproposed\b|\bvoorgestelde\b", re.I)
FOR_COMMENT = re.compile(
    r"\bfor (?:public |further )?comments?\b|\bcomments? (?:invited|requested)\b|\bcalls? for (?:public )?comments?\b"
    r"|\binvitation (?:of|for|to) (?:the )?(?:public |written |interested )?(?:comments?|submissions?|representations?)"
    r"|\bpublic comments?\b|\bkommentaar\b|\bvir kommentaar\b|\bintention to\b",
    re.I,
)
REGULATIONS = re.compile(r"\bregulations?\b|\bregulasies?\b", re.I)
RULES = re.compile(r"\brules\b|\breëls\b", re.I)
PARENT = re.compile(
    r"^(.{3,160}?(?:\bAct\b|wet)(?:,?\s*(?:No\.?\s*\d+\s*of\s*)?(?:18|19|20)\d\d)?)\s*:", re.I
)


def notice_type(row: dict) -> tuple[str | None, str]:
    """(type, what typed it) for a notice row, or (None, why it is left out): a draft or a call for
    comment is left out; a proclamation by its notice; a regulation by the title or its Regulation
    Gazette number; rules by the title; anything else is a notice."""
    title = row["title"]
    if DRAFT.search(title):
        return None, "draft"
    if FOR_COMMENT.search(title) or row.get("comment_by"):
        return None, "for comment"
    if row.get("notice_kind") == "P":
        return "proclamation", "notice kind (Proclamation)"
    if REGULATIONS.search(title):
        return "regulation", "title"
    if RULES.search(title):
        return "rules", "title"
    if row.get("rg_number"):
        return "regulation", "Regulation Gazette number"
    return "notice", "notice kind" if row.get("notice_kind") else "no other mark"


WAVE1_TYPES = ("regulation", "rules")


def notice_details(row: dict, kind: str, typed_by: str) -> dict:
    listed = row_details(row)
    title = row["title"]
    parent = PARENT.match(title)
    listed.update(
        {
            "year": int(row["document_date"][:4]) if row.get("document_date") else None,
            "parent_act": clean(parent.group(1)) if parent else None,
            "in_regulation_gazette": True if row.get("rg_number") else None,
            "typed_by": typed_by,
        }
    )
    if m := ACT_NUMBER.search(title):
        listed["names_act"] = f"Act {m.group(1)} of {m.group(2)}"
    return listed


def all_before_wave1(found_rows: list[dict]) -> bool:
    dated = [r.get("document_date") for r in found_rows if r.get("document_date")]
    return bool(dated) and all(d < WAVE1_FROM for d in dated)


def read_notices(client, found, state: dict, log=print, budget=None) -> None:
    """The notices list from the newest page, until the first page whose entries are all dated before
    2020: regulations and rules (wave 1) with their record pages (up to the run's share, newest
    first); proclamations and other notices recorded without reading their record pages; drafts and
    calls for comment left out."""
    pages = RecordPages(client, found, state, log, budget)
    counts = {"rows": 0, "before_2020": 0, "outside_wave_1": 0}
    collected, page, last, stopped_by_date, stop = read_list(
        client, found, pages, NOTICES, log, "govza-notices", until=all_before_wave1
    )
    counts["rows"] = len(collected)
    stop = each_row(pages, collected, lambda row, url: notice_row(found, pages, row, url, counts)) or stop
    pages.note()
    if stopped_by_date:
        found.complete = False
        found.notes.append(
            f"stopped by design at page {page} of {last}: its entries are all dated before {WAVE1_FROM}; "
            "older pages were left (wave 1 is national regulations 2020-2026)"
        )
    found.notes.append(
        f"{counts['outside_wave_1']} proclamations and other notices recorded without their files "
        "(record pages not read; wave 1 takes regulations and rules); the owner's scope decision on "
        "notices is pending"
    )
    for seed in NOTICE_SEEDS:
        found.add(
            seed["url"],
            seed["type"],
            {**seed["listed"], "typed_by": "seed", "file_name": seed["url"].rsplit("/", 1)[-1]},
            listing_url="the banking and fintech survey of 2026-12-08",
        )
    found.cursor = {
        "pages_read": page,
        "last_page": last,
        **counts,
        "stopped_by_date": stopped_by_date,
        "seeds": len(NOTICE_SEEDS),
    }
    if stop:
        raise stop


def notice_row(found, pages: RecordPages, row: dict, listing_url: str, counts: dict) -> None:
    title = row["title"]
    why = sane_title(title)
    if why:
        found.reject(why, title=title, record_url=row["record_page"])
        return
    if not row.get("document_date"):
        found.reject("no date", title=title, record_url=row["record_page"])
        return
    if row["document_date"] < WAVE1_FROM:
        counts["before_2020"] += 1
        found.reject(
            f"dated before {WAVE1_FROM} (wave 1 is 2020-2026)", title=title, date=row["document_date"]
        )
        return
    kind, typed_by = notice_type(row)
    if kind is None:
        found.reject(typed_by, title=title, record_url=row["record_page"], date=row["document_date"])
        return
    listed = notice_details(row, kind, typed_by)
    if kind not in WAVE1_TYPES:
        counts["outside_wave_1"] += 1
        found.no_file(
            kind,
            listed,
            "outside wave 1 (regulations and rules): record page not read",
            record_url=row["record_page"],
            listing_url=listing_url,
        )
        return
    record = pages.files(row, listed)
    if isinstance(record, str):
        found.no_file(kind, listed, record, record_url=row["record_page"], listing_url=listing_url)
    elif record is not None:
        add_files(found, kind, listed, row, record, listing_url)
