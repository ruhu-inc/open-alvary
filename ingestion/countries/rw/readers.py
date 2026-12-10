"""How each Rwandan regulator's listing is read (ingestion.countries.rw). A reader asks only for listing
pages and data feeds, never a document; it records each listed document once, with what its listing
says normalised ("listed") and the source's own record ("raw"), and logs what it leaves out and why."""

import re
from datetime import date
from urllib.parse import quote, urljoin, urlsplit

from ingestion import filelist
from ingestion.catalogue_engine import (
    SourceStopped,
    _json,
    _ok,
    _soup,
    clean,
    file_name,
    fragment,
    on_path,
    sane_title,
    to_date,
    year_in,
)

from .sources import SOURCES

BNR = "https://www.bnr.rw"
BNR_HOSTS = {"www.bnr.rw", "bnr.rw"}
BNR_TYPES = {"laws": "law", "regulations": "regulation", "directives": "directive", "guidelines": "guideline"}
BNR_NOT_LAW = re.compile(
    r"risk assessment|\bMER\b|mutual evaluation|privacy policy|\bdigest\b|procurement|\breport\b"
    r"|frequently asked|\bFAQs?\b",
    re.I,
)
BNR_DRAFT = re.compile(r"\bdraft\b|consultation", re.I)
# The word an instrument's title begins with (English, French or Kinyarwanda), and its kind.
BNR_KINDS = (
    (r"organic law|itegeko ngenga", "organic_law"),
    (r"law\b|loi\b|itegeko\b", "law"),
    (r"regulations?\b|r[eè]glement|amabwiriza rusange", "regulation"),
    (r"directives?\b|amabwiriza\b", "directive"),
    (r"instructions?\b", "instructions"),
    (r"guidelines?\b|guidance\b", "guideline"),
)


def bnr_kind(title: str, listed_type: str | None) -> str:
    """The kind the title's first words name ("Regulation No 44/2022 …"), else the list's type, else a
    framework or other paper's: guideline."""
    head = re.sub(r"^\W*(?:the|new|fic|dgf|aml-cft(?: general)?)\s+", "", title, flags=re.I)
    for pattern, kind in BNR_KINDS:
        if re.match(pattern, head, re.I):
            return kind
    return BNR_TYPES.get((listed_type or "").lower(), "guideline")


def read_bnr(client, found, state: dict, log=print, budget=None) -> None:
    counts = {}
    for name, sector in SOURCES["bnr"]["lists"].items():
        url = f"{BNR}/{name}"
        entries = _json(_ok(client.get(url)))
        if not isinstance(entries, list):
            entries = [entries]
        counts[name] = len(entries)
        for entry in entries:
            if isinstance(entry, dict):
                bnr_entry(found, entry, name, sector, url)
    found.cursor = {"lists": counts}


def bnr_entry(found, entry: dict, list_name: str, sector: str, listing_url: str) -> None:
    title = clean(entry.get("name"))
    link = (entry.get("file") or "").strip()
    if not link:
        found.reject("no file", url=listing_url, title=title)
        return
    url = urljoin(BNR + "/", quote(link, safe="/%-._~()[]'"))
    what = {"url": url, "title": title, "list": list_name}
    why = on_path(url, BNR_HOSTS, r"^/documents/.+\.(?:pdf|docx?)$") or sane_title(title)
    if why:
        found.reject(why, **what)
        return
    if BNR_NOT_LAW.search(title):
        found.reject("not a legal instrument (risk assessment, evaluation report, digest or policy)", **what)
        return
    if BNR_DRAFT.search(title):
        found.reject("a draft or consultation, not an instrument in force", **what)
        return
    status = re.search(r"-\s*(CURRENT|REPEALED)\s*$", title, re.I)
    modified = to_date(entry.get("date_last_modified"))
    found.add(
        url,
        bnr_kind(title, entry.get("type")),
        {
            "title": title,
            "year": year_in(title),
            "modified": modified,
            "summary": clean(entry.get("summary"))[:2000] or None,
            "keywords": clean(entry.get("keywords")) or None,
            "listed_type": entry.get("type"),
            "sector": sector,
            "list": list_name,
            "status_as_listed": status.group(1).lower() if status else None,
            "record_id": entry.get("id"),
            "file_name": file_name(url),
        },
        raw=entry,
        listing_url=listing_url,
    )


# --- the Capital Market Authority and the Financial Intelligence Centre --------------------------------

# A regulator's title begins with the instrument it is: an order's maker first, a code of conduct is
# the regulator's own guidance, then the National Bank's words.
REGULATOR_KINDS = (
    (r"presidential order|iteka rya perezida", "presidential_order"),
    (r"prime minister'?s order|iteka rya minisitiri w'intebe", "prime_ministers_order"),
    (r"ministerial order|iteka rya minisitiri", "ministerial_order"),
    (r"orders?\b|iteka\b", "order"),
    (r"codes? of conduct", "guideline"),
    *BNR_KINDS,
)
REGULATOR_DRAFT = re.compile(r"\bdraft\b|consultation|for (?:public )?comments?", re.I)


def regulator_kind(title: str, default: str) -> str:
    """The kind the title's first words name ("Ministerial Order N° …", "Regulations n° 001/FIC/2026 …"),
    else the kind of the list it is in."""
    head = re.sub(r"^\W*(?:the|new|fic|fiu|cma|rwanda)\s+", "", title, flags=re.I)
    for pattern, kind in REGULATOR_KINDS:
        if re.match(pattern, head, re.I):
            return kind
    return default


def month_first(text: str | None) -> str | None:
    """'10/30/2026' (the Capital Market Authority's cards put the month first) -> '2026-10-30'."""
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/((?:19|20)\d\d)", " ".join((text or "").split()))
    if not m:
        return None
    try:
        return date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:
        return None


CMA = "https://www.cma.rw"
CMA_HOSTS = {"www.cma.rw", "cma.rw"}
CMA_PAGES = 20  # the most pages one list is followed for (the longest had 3 in 2026-12)


def read_cma(client, found, state: dict, log=print, budget=None) -> None:
    counts = {}
    for name, default in SOURCES["cma"]["lists"].items():
        url, seen, pages = f"{CMA}/regulatory-framework/{name}", set(), 0
        counts[name] = 0
        while url and url not in seen:
            if pages >= CMA_PAGES:
                raise SourceStopped(f"{name} has more than {CMA_PAGES} pages")
            seen.add(url)
            pages += 1
            soup = _soup(client.get(url))
            cards = soup.select(".documents-list .docs-item-card")
            if pages == 1 and not cards and not soup.select(".documents-list"):
                raise SourceStopped(f"no document list at {url}: the page has changed")
            for card in cards:
                counts[name] += 1
                cma_card(found, card, name, default, url)
            following = [
                a for a in soup.select(".documents-pagination a[href]") if "next" in a.get_text().lower()
            ]
            url = urljoin(url, following[0]["href"]) if following else None
    found.cursor = {"lists": counts}


def cma_card(found, card, list_name: str, default: str, listing_url: str) -> None:
    heading = card.select_one(".docs-item-title")
    title = clean(heading.get_text(" ") if heading else "")
    link = card.select_one("a.docs-item-download[href]") or card.select_one("a[href]")
    if link is None:
        found.reject("no file", url=listing_url, title=title)
        return
    url = urljoin(CMA + "/", quote(link["href"].strip(), safe="/%-._~()[]'"))
    what = {"url": url, "title": title, "list": list_name}
    why = on_path(url, CMA_HOSTS, r"^/fileadmin/.+\.(?:pdf|docx?)$") or sane_title(title)
    if why:
        found.reject(why, **what)
        return
    if list_name == "eac-directives":
        found.reject("an East African Community directive (regional): waits for the owner's decision", **what)
        return
    if REGULATOR_DRAFT.search(title):
        found.reject("a draft or consultation, not an instrument in force", **what)
        return
    shown = card.select_one(".docs-item-date")
    size = card.select_one(".docs-item-size")
    size_text = clean(size.get_text(" ")) if size else ""
    found.add(
        url,
        regulator_kind(title, default),
        {
            "title": title,
            "year": year_in(title),
            "date_as_listed": month_first(shown.get_text(" ") if shown else None),
            "size": size_text or None,
            "size_bytes": filelist.size_bytes(size_text),
            "list": list_name,
            "file_name": file_name(url),
        },
        raw=fragment(card),
        listing_url=listing_url,
    )


FIC = "https://www.fic.gov.rw"
FIC_HOSTS = {"www.fic.gov.rw", "fic.gov.rw"}
FIC_PAGES = 40  # the most listing pages read in one run (13 in 2026-12)


def fic_title(name: str) -> str:
    """A file list shows the file name: 'FIC_Guideline_on_Record_Keeping__January_2026.pdf' ->
    'FIC Guideline on Record Keeping January 2026'."""
    return clean(re.sub(r"_+", " ", re.sub(r"\.(?:pdf|docx?)$", "", name or "", flags=re.I)))


def read_fic(client, found, state: dict, log=print, budget=None) -> None:
    start = SOURCES["fic"]["url"]
    top = filelist.parse_listing(_ok(client.get(start)).text, start)
    wanted = SOURCES["fic"]["folders"]
    queue, roots = [], {}
    for name in wanted:
        folder = next((f for f in top.folders if f["path"].rstrip("/").rsplit("/", 1)[-1] == name), None)
        if folder is None:
            raise SourceStopped(f"the folder {name} is not listed at {start}: the page has changed")
        roots[folder["path"]] = name
        queue.append(folder["url"])
    done, counts, pages = set(), {name: 0 for name in wanted}, 0
    while queue:
        url = queue.pop(0)
        query = filelist._query(url)
        key = (query.get(filelist.PATH_KEY, ""), int(query.get(filelist.PAGE_KEY, "1") or 1))
        if key in done:
            continue
        if pages >= FIC_PAGES:
            raise SourceStopped(f"more than {FIC_PAGES} listing pages")
        pages += 1
        listing = filelist.parse_listing(_ok(client.get(url)).text, url)
        done.add((listing.path, listing.page))
        root = next((p for p in roots if listing.path.startswith(p)), None)
        if root is None:
            found.notes.append(f"left a page outside the folders read: {listing.path}")
            continue
        queue.extend(f["url"] for f in listing.folders if f["path"].startswith(root))
        queue.extend(p["url"] for p in listing.pages)
        for row in listing.files:
            counts[roots[root]] += 1
            fic_file(found, row, roots[root], listing.path, url)
    found.cursor = {"folders": counts}


def fic_file(found, row: dict, folder: str, path: str, listing_url: str) -> None:
    url = row["url"]
    title = fic_title(row.get("name") or file_name(url))
    what = {"url": url, "title": title, "folder": path}
    # Two directives are kept without a file extension (seen 2026-12-10): a name with no dot is taken.
    why = on_path(url, FIC_HOSTS, r"^/fileadmin/user_upload/.+/(?:[^/.]+|[^/]+\.(?:pdf|docx?))$")
    why = why or sane_title(title)
    if why:
        found.reject(why, **what)
        return
    if urlsplit(url).path.rsplit("/", 2)[-2] != path.rstrip("/").rsplit("/", 1)[-1]:
        found.notes.append(f"{url} is listed in {path}, not in its own folder")
    if REGULATOR_DRAFT.search(title):
        found.reject("a draft or consultation, not an instrument in force", **what)
        return
    found.add(
        url,
        regulator_kind(title, SOURCES["fic"]["folders"][folder]),
        {
            "title": title,
            "year": year_in(title),
            "modified": filelist.listed_date(row.get("modified")),
            "size": row.get("size") or None,
            "size_bytes": filelist.size_bytes(row.get("size") or ""),
            "folder": path,
            "file_name": file_name(url),
        },
        raw=row,
        listing_url=listing_url,
    )


READERS = {"bnr": read_bnr, "cma": read_cma, "fic": read_fic}
