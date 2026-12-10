"""South Africa's financial regulators on plain sites (wave 3, banking and fintech survey of 2026-12-08):
the Financial Intelligence Centre (FIC) and the National Credit Regulator (NCR).

FIC (www.fic.gov.za, WordPress with Document Library Pro): its compliance pages build their tables in
the browser from the site's document feed (/wp-json/wp/v2/dlp_document), one category a list: 98
directives, 99 guidance notes, 97 public compliance communications (PCCs). Each entry gives its title,
posting date, its own page and the file's address and rounded size. The FIC Act and the Money Laundering
and Terrorist Financing Control Regulations are not in the feed: they are linked from the About page.
Sanctions, general notices, media releases, tenders, reports and the archive are other categories and
are never asked for.

NCR (www.ncr.org.za, Joomla): plain HTML pages. The Act page (the National Credit Act, its amendment
Acts and the regulations made under it), the guidelines table, the circulars table (date and title a
row; whether circulars are in scope waits for the owner) and the legislation page (regulations among
the PAIA manual and its forms). Public notices (adverts) are not read.

Drafts and calls for comment are left out with the reason, as on the other South African sources."""

import html
import re
from urllib.parse import quote, urljoin, urlsplit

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

from .govza import size_bytes

DRAFT = re.compile(
    r"\bdraft\b|\bproposed\b|for (?:public )?comments?\b|for consultation\b|call for comments?"
    r"|request(?:s)? for (?:written )?comments?|invitation to submit comments?",
    re.I,
)
FILE = re.compile(r"\.(?:pdf|docx?)$", re.I)


def address(base: str, href: str) -> str:
    """A link made absolute and https, its path's spaces and other unsafe characters escaped (what is
    escaped already is kept)."""
    url = urljoin(base, (href or "").strip())
    if url.startswith("http://"):
        url = "https://" + url[len("http://") :]
    parts = urlsplit(url)
    path = re.sub(r"/{2,}", "/", quote(parts.path, safe="/%:@!$&'()*+,;=-._~"))
    return parts._replace(path=path).geturl()


def rounded_size(text: str | None) -> int | None:
    """'227 KB' or '1 MB' (the feed's rounded size) -> bytes; None when it says no size."""
    m = re.fullmatch(r"\s*([\d.,]+)\s*(B|bytes|KB|MB|GB)\s*", text or "", re.I)
    return size_bytes(m.group(1), m.group(2)) if m else None


# --- the Financial Intelligence Centre ------------------------------------------------------------

FIC = "https://www.fic.gov.za"
FIC_HOSTS = {"www.fic.gov.za"}
FIC_FILES = r"^/wp-content/uploads/.+\.(?:pdf|docx?)$"
FIC_ABOUT = f"{FIC}/about/"
PER_PAGE = 100
MOST_PAGES = 20  # of one category: 2,000 entries, far past the 45 PCCs of 2026-12-10
# (category id, the list's name, the kind its entries are, the instrument as the FIC calls it)
FIC_CATEGORIES = (
    (98, "directives", "directive", "directive"),
    (99, "guidance notes", "guideline", "guidance note"),
    (97, "public compliance communications", "guideline", "public compliance communication"),
)
FIC_FIELDS = "id,date,modified,slug,link,title,doc_categories,download_url,file_size,filename"
FIC_NUMBER = re.compile(
    r"^\W*(?:Revised\s+)?((?:Directive|Guidance\s+Note|PCC)\s*(?:No\.?\s*)?[O0]?\d+[A-Z]?)"
    r"(?:\s+of\s+((?:19|20)\d\d))?",
    re.I,
)


def fic_feed(category: int, page: int) -> str:
    return (
        f"{FIC}/wp-json/wp/v2/dlp_document?doc_categories={category}&per_page={PER_PAGE}&page={page}"
        f"&_fields={FIC_FIELDS}"
    )


def read_fic(client, found, state: dict, log=print, budget=None) -> None:
    counts = {}
    for category, name, kind, instrument in FIC_CATEGORIES:
        page, listed = 1, 0
        while True:
            url = fic_feed(category, page)
            answer = _ok(client.get(url))
            entries = _json(answer)
            if not isinstance(entries, list):
                raise SourceStopped(f"the FIC feed answered no list at {url}: the site changed")
            for entry in entries:
                fic_entry(found, entry, name, kind, instrument, url)
            listed += len(entries)
            pages = answer.headers.get("x-wp-totalpages")
            last = int(pages) if pages and pages.isdigit() else None
            if (last is not None and page >= last) or len(entries) < PER_PAGE or not entries:
                break
            page += 1
            if page > MOST_PAGES:
                found.complete = False
                found.notes.append(f"{name}: stopped after {MOST_PAGES} feed pages")
                break
        counts[name] = listed
        log(f"fic: {name}: {listed} listed")
    about = fic_about(client, found)
    counts["about page"] = about
    log(f"fic: about page: {about} laws")
    if not found.items:
        raise SourceStopped("the FIC feed listed no file: the site changed")
    found.cursor = {"listed": counts, "items": len(found.items)}


def fic_entry(found, entry: dict, name: str, kind: str, instrument: str, listing_url: str) -> None:
    title = clean(html.unescape((entry.get("title") or {}).get("rendered") or ""))
    url = address(FIC, entry.get("download_url") or "")
    what = {"url": url, "title": title, "list": name, "record_url": entry.get("link")}
    why = sane_title(title) or (on_path(url, FIC_HOSTS, FIC_FILES) if entry.get("download_url") else None)
    if why:
        found.reject(why, **what)
        return
    if DRAFT.search(title):
        found.reject("a draft or consultation, not an instrument in force", **what)
        return
    posted = to_date(entry.get("date"))
    number = FIC_NUMBER.match(title)
    listed = {
        "title": title,
        "instrument": instrument,
        "number": clean(number.group(1)) if number else None,
        "year": year_in(title) or (int(posted[:4]) if posted else None),
        "posted": posted,
        "modified": to_date(entry.get("modified")),
        "list": name,
        "categories": entry.get("doc_categories"),
        "size_bytes": rounded_size(entry.get("file_size")),
        "size_as_listed": entry.get("file_size"),
        "publisher": "Financial Intelligence Centre",
    }
    if not entry.get("download_url"):
        found.no_file(kind, listed, "the feed gives no file", record_url=entry.get("link"))
        return
    found.add(
        url,
        kind,
        {**listed, "file_name": file_name(url)},
        raw={k: v for k, v in entry.items() if k != "_links"},
        listing_url=listing_url,
        record_url=entry.get("link"),
    )


def fic_kind(title: str) -> str | None:
    if re.search(r"\bregulations?\b", title, re.I):
        return "regulation"
    if re.search(r"\bAct\b", title):
        return "act"
    return None


def fic_about(client, found) -> int:
    """The laws the About page links (the FIC Act, the MLTFC Regulations, POCDATARA): its PDFs under
    /wp-content/uploads/ whose link names an Act or regulations, outside the menus."""
    soup = _soup(client.get(FIC_ABOUT))
    links: dict[str, list] = {}
    for a in soup.find_all("a", href=True):
        url = address(FIC_ABOUT, a["href"])
        if not FILE.search(urlsplit(url).path) or any(
            p.name in ("nav", "header", "footer") or "menu" in " ".join(p.get("class") or [])
            for p in a.parents
        ):
            continue
        links.setdefault(url, []).append(a)
    kept = 0
    for url, anchors in links.items():
        texts = [clean(a.get_text(" ")) for a in anchors]
        named = [t for t in texts if t and not re.match(r"click here|download|read", t, re.I)]
        title = max(named, key=len) if named else ""
        what = {"url": url, "title": title or texts[0], "list": "about page"}
        why = on_path(url, FIC_HOSTS, FIC_FILES) or sane_title(title)
        kind = fic_kind(title)
        if why or not kind:
            found.reject(why or "on the About page but names no Act or regulations", **what)
            continue
        found.add(
            url,
            kind,
            {
                "title": title,
                "year": year_in(title),
                "list": "about page",
                "file_name": file_name(url),
                "link_texts": texts if len(texts) > 1 else None,
                "publisher": "Financial Intelligence Centre",
            },
            raw=fragment(anchors[0].parent),
            listing_url=FIC_ABOUT,
        )
        kept += 1
    return kept


# --- the National Credit Regulator ----------------------------------------------------------------

NCR = "https://www.ncr.org.za"
NCR_HOSTS = {"www.ncr.org.za"}
NCR_FILES = r"^/(?:documents|phocadownload|images)/.+\.(?:pdf|docx?)$"
# (the page's name, its address, the kind its entries are when their titles name none)
NCR_PAGES = (
    ("the act", f"{NCR}/index.php/act/download-the-act", "regulation"),
    ("guidelines", f"{NCR}/index.php/publications/guidelines", "guideline"),
    ("circulars", f"{NCR}/index.php/publications/circulars", "circular"),
    ("legislation", f"{NCR}/index.php/publications/legislation", None),
)
NCR_NOT_LAW = re.compile(r"\bPAIA\b|\bmanual\b|\bforms?\b|\brequest form\b|\bappeal form\b", re.I)
GENERIC = re.compile(r"^(?:click here to download|click here|download)(?:\s+the)?\s*", re.I)
MONTH_YEAR = re.compile(
    r"^(January|February|March|April|May|June|July|August|September|October|November|December)\s+"
    r"((?:19|20)\d\d)$",
    re.I,
)
CIRCULAR_NO = re.compile(
    r"\bcircular\s+(?:no\.?\s*)?(\d{1,2})\s*(?:of\s+)?(?:[A-Z][a-z]+\s+)?((?:19|20)\d\d)\b", re.I
)
MONTHS = "january february march april may june july august september october november december".split()


def month_of(text: str) -> str | None:
    """'November 2026' -> '2026-11' (the circulars table's date column)."""
    m = MONTH_YEAR.match(clean(text))
    return f"{m.group(2)}-{MONTHS.index(m.group(1).lower()) + 1:02d}" if m else None


def ncr_title(link) -> tuple[str, str]:
    """A link's title and where it came from: its words, or (when they only say "click here to
    download the act") its title attribute or its file name."""
    words = clean(link.get_text(" "))
    rest = clean(GENERIC.sub("", words))
    if words and (not GENERIC.match(words) or len(rest.split()) > 2):
        return (rest if GENERIC.match(words) else words), "link text"
    attribute = clean(re.sub(r"\.(?:pdf|docx?)$", "", link.get("title") or "", flags=re.I))
    if len(attribute.split()) > 2:
        return attribute, "title attribute"
    name = re.sub(r"\.(?:pdf|docx?)$", "", file_name(link["href"].strip()), flags=re.I)
    return clean(name.replace("_", " ")), "file name"


def ncr_kind(title: str, default: str | None, page: str) -> str | None:
    if page in ("the act", "legislation"):
        if re.search(r"\bAct\b", title) and not re.search(r"\bregulations?\b", title, re.I):
            return "act"
        if re.search(r"\bregulations?\b|\bfee structure\b", title, re.I):
            return "regulation"
    return default


def read_ncr(client, found, state: dict, log=print, budget=None) -> None:
    counts = {}
    for page, url, default in NCR_PAGES:
        soup = _soup(client.get(url))
        body = soup.select_one("section.entry-content") or soup.select_one("article")
        if body is None:
            raise SourceStopped(f"no article on {url}: the page changed")
        counts[page] = ncr_page(found, body, page, url, default)
        log(f"ncr: {page}: {counts[page]} documents")
    if not found.items:
        raise SourceStopped("no NCR page lists a document: the pages changed")
    found.cursor = {"pages": counts, "items": len(found.items)}


def ncr_page(found, body, page: str, page_url: str, default: str | None) -> int:
    kept = 0
    for link in body.find_all("a", href=True):
        href = link["href"].strip()
        if not href or href.startswith(("#", "mailto:", "javascript:")):
            continue
        url = address(page_url, href)
        if not re.search(r"\.\w{2,4}$", urlsplit(url).path):
            continue  # a link to another page, not a file
        title, title_from = ncr_title(link)
        row = link.find_parent("tr")
        what = {"url": url, "title": title, "page": page}
        if not FILE.search(urlsplit(url).path):
            found.reject("not a PDF or Word file", **what)
            continue
        why = on_path(url, NCR_HOSTS, NCR_FILES) or sane_title(title)
        if why:
            found.reject(why, **what)
            continue
        row_text = clean(row.get_text(" ")) if row is not None else title
        if DRAFT.search(title) or DRAFT.search(row_text):
            found.reject(
                "a draft, proposal or call for comments (or its annexure), not a rule in force", **what
            )
            continue
        if page == "legislation" and NCR_NOT_LAW.search(title):  # its PAIA manual and forms
            found.reject("a manual or form, not a law", **what)
            continue
        kind = ncr_kind(title, default, page)
        if kind is None:
            found.reject("names no Act or regulations", **what)
            continue
        cells = row.find_all("td") if row is not None else []
        posted = next((month_of(c.get_text(" ")) for c in cells if month_of(c.get_text(" "))), None)
        number = CIRCULAR_NO.search(title) if kind == "circular" else None
        listed = {
            "title": title,
            "number": f"Circular {int(number.group(1))} of {number.group(2)}" if number else None,
            "title_from": title_from if title_from != "link text" else None,
            "title_attribute": clean(link.get("title")) or None,
            "year": year_in(title) or (int(posted[:4]) if posted else None),
            "posted": posted,
            "page": page,
            "file_name": file_name(url),
            "publisher": "National Credit Regulator",
        }
        found.add(url, kind, listed, raw=fragment(row or link.parent), listing_url=page_url)
        kept += 1
    return kept
