"""How each Ghanaian source's listing is read (ingestion.countries.gh). A reader asks only for listing
pages, data feeds and robots.txt, never a document; it records each listed document once, with what
its listing says normalised ("listed") and the source's own record ("raw"), and logs what it leaves out
and why. A file under a path robots.txt disallows is listed as refused and never requested."""

import re
from urllib.parse import quote, unquote, urljoin, urlsplit

from ingestion.catalogue_engine import (
    Failures,
    SourceStopped,
    _json,
    _ok,
    _soup,
    clean,
    file_name,
    fragment,
    https,
    on_path,
    sane_title,
    to_date,
    year_in,
)

from .sources import SOURCES

# --- what a Ghanaian title says --------------------------------------------------------------------

_NO_LETTER = r"(?<![A-Za-z])"
_MARK = r"\.?\s*-?\s*(?:No\.?\s*)?"
INSTRUMENT_NUMBERS = (
    (
        "constitutional_instrument",
        "C.I.",
        re.compile(
            _NO_LETTER
            + r"C\s*\.\s*-?\s*I"
            + _MARK
            + r"(\d{1,4})(?!\d)|"
            + _NO_LETTER
            + r"CI\s*(\d{1,4})(?!\d)",
            re.I,
        ),
    ),
    (
        "legislative_instrument",
        "L.I.",
        re.compile(_NO_LETTER + r"L\s*\.?\s*-?\s*I" + _MARK + r"(\d{3,4})(?!\d)", re.I),
    ),
    (
        "executive_instrument",
        "E.I.",
        re.compile(
            _NO_LETTER
            + r"E\s*\.\s*-?\s*I"
            + _MARK
            + r"(\d{1,4})(?!\d)|"
            + _NO_LETTER
            + r"EI\s*(\d{1,4})(?!\d)",
            re.I,
        ),
    ),
)
DECREE_NUMBER = re.compile(
    _NO_LETTER
    + r"(P\.?\s*N\.?\s*D\.?\s*C\.?\s*Law|P\.?\s*N\.?\s*D\.?\s*C\.?\s*L|N\.?\s*R\.?\s*C\.?\s*D|S\.?\s*M\.?\s*C\.?\s*D"
    r"|N\.?\s*L\.?\s*C\.?\s*D|A\.?\s*F\.?\s*R\.?\s*C\.?\s*D)\.?\s*(?:No\.?\s*)?(\d{1,4})(?!\d)",
    re.I,
)
ACT_NUMBER = re.compile(_NO_LETTER + r"Act\s*[,.]?\s*(?:No\.?\s*)?(\d{1,4})(?!\d)", re.I)
REVISED = re.compile(r"\(revised\)|\brev(?:ised)?\.?\s*ed(?:ition)?\b|\brevised edition\b", re.I)
BILL = re.compile(
    r"\bbills?\b(?:\s*,?\s*(?:no\.?\s*\d+\s*,?\s*)?(?:of\s+)?(?:18|19|20)\d\d)?\s*(?:\([^)]*\))?\s*$", re.I
)
INSTRUMENTS = ("act", "decree", "constitutional_instrument", "legislative_instrument", "executive_instrument")
# what each marked kind's title may say in words (an L.I. is a set of regulations or rules ...); a marker
# in a title whose words name another kind is a reference ("Guidelines under Act 775"), not its number
AGREES = {
    "act": {None, "act"},
    "decree": {None, "decree", "act"},
    "constitutional_instrument": {
        None,
        "constitutional_instrument",
        "regulation",
        "rules",
        "act",
        "constitution",
    },
    "legislative_instrument": {None, "legislative_instrument", "regulation", "rules", "act", "code"},
    "executive_instrument": {None, "executive_instrument", "regulation", "rules", "act"},
}


def _plain(text: str) -> str:
    """A title or file name with its separators as spaces ('SEC-Regulations-2003-LI-1728.pdf')."""
    text = re.sub(r"\.(pdf|docx?|zip|xlsx?)$", "", text or "", flags=re.I)
    return " ".join(re.sub(r"[_+]|(?<=[A-Za-z0-9.])-(?=[A-Za-z0-9])", " ", text).split())


def instrument_number(text: str) -> tuple[str | None, str | None]:
    """The kind and number a title (or file name) gives by its marker: ('legislative_instrument',
    'L.I. 2415'), ('constitutional_instrument', 'C.I. 126'), ('decree', 'NRCD 323'), ('act', 'Act 1038').
    An Act "number" that is a year (1900-2099) is a year, not a number: Act numbers are below 1200."""
    plain = _plain(text)
    for kind, label, pattern in INSTRUMENT_NUMBERS:
        m = pattern.search(plain)
        if m:
            return kind, f"{label} {int(next(g for g in m.groups() if g))}"
    m = DECREE_NUMBER.search(plain)
    if m:
        prefix = re.sub(r"[^A-Z]", "", m.group(1).upper()).replace("PNDCLAW", "PNDCL")
        return "decree", f"{prefix} {int(m.group(2))}"
    for m in ACT_NUMBER.finditer(plain):
        if not 1900 <= int(m.group(1)) <= 2099:
            return "act", f"Act {int(m.group(1))}"
    return None, None


def title_year(text: str) -> int | None:
    """The year a title names, not counting its instrument numbers ('Regulations, 2011 (L.I. 1994)' is
    2011, not 1994)."""
    plain = _plain(text)
    for _, _, pattern in INSTRUMENT_NUMBERS:
        plain = pattern.sub(" ", plain)
    plain = DECREE_NUMBER.sub(" ", plain)
    plain = ACT_NUMBER.sub(lambda m: m.group(0) if 1900 <= int(m.group(1)) <= 2099 else " ", plain)
    return year_in(plain)


def words_kind(title: str) -> str | None:
    """The kind of document a title names in words (not by a numbered marker), or None."""
    t = _plain(title).lower()
    if BILL.search(t):
        return "bill"
    if re.search(r"\bconstitutional instruments?\b", t):
        return "constitutional_instrument"
    if re.search(r"\blegislative instruments?\b", t):
        return "legislative_instrument"
    if re.search(r"\bexecutive instruments?\b", t):
        return "executive_instrument"
    if re.search(r"\bconstitution\b", t) and not re.search(r"\bacts?\b", t):
        return "constitution"
    if re.search(r"\bpractice directions?\b|^pd\b", t):
        return "practice_direction"
    if re.search(r"\bguidelines?\b|\bguidance\b|\bguide\b|^ag\b", t):
        return "guideline"
    if re.search(r"\bdirectives?\b", t):
        return "directive"
    if re.search(r"\bcirculars?\b", t):
        return "circular"
    if re.search(r"\bdecrees?\b", t):
        return "decree"
    if re.search(r"\bacts?\b", t):
        return "act"
    if re.search(r"\bregulations?\b", t):
        return "regulation"
    if re.search(r"\brules\b", t):
        return "rules"
    if re.search(r"\bcodes?\b|\bmanual\b", t):
        return "code"
    if re.search(r"\bframework\b", t):
        return "guideline"
    if re.search(r"\bnotice\b", t):
        return "notice"
    return None


UNDER = re.compile(r"\b(?:made\s+)?under\b|\bpursuant to\b", re.I)


def classify(title: str, also: str | None = None) -> tuple[str | None, str | None, str | None]:
    """(kind, number, mentioned): the kind a title names, its own instrument number (from the title, or
    else from `also`, its file's name or alternative title), and a number it only refers to
    ("Guidelines under Act 775": a guideline, no number of its own, mentioning Act 775)."""
    own, *reference = UNDER.split(title, maxsplit=1)
    words = words_kind(own)
    marked, number = instrument_number(own)
    referred, mentioned = instrument_number(reference[0]) if reference else (None, None)
    if not number and referred not in (None, "act", "decree"):  # "... made under s. 5, L.I. 2999"
        marked, number, mentioned = referred, mentioned, None
    if not number and also:
        marked, number = instrument_number(also)
    if marked and words not in AGREES[marked]:
        return words, None, number or mentioned
    return marked or words, number, mentioned


def title_kind(title: str) -> str | None:
    return classify(title)[0]


def version_of(text: str) -> str | None:
    return "revised edition" if REVISED.search(text or "") else None


def dmy(text) -> str | None:
    """'05-04-1993' (day first, as the Parliament table writes dates) or any date to_date reads."""
    m = re.fullmatch(r"\s*(\d{1,2})-(\d{1,2})-((?:18|19|20)\d\d)\s*", str(text or ""))
    return to_date(f"{m.group(1)}/{m.group(2)}/{m.group(3)}") if m else to_date(text)


def address(base: str, href: str) -> str:
    """A link as an address: made absolute, https, and its path's spaces and other unsafe characters
    escaped (what is escaped already is kept)."""
    url = https(urljoin(base, (href or "").strip()))
    parts = urlsplit(url)
    path = re.sub(r"/{2,}", "/", quote(parts.path, safe="/%:@!$&'()*+,;=-._~"))
    return parts._replace(path=path).geturl()


DOCUMENT = re.compile(r"\.(pdf|docx?)$", re.I)
NOT_A_DOCUMENT = re.compile(r"\.(zip|rar|xlsx?|csv|pptx?|jpe?g|png)$", re.I)


def document_or_reason(url: str) -> str | None:
    """Why a file is not a document the fetch takes (a ZIP archive, a spreadsheet, an image), or None."""
    path = urlsplit(url).path
    if NOT_A_DOCUMENT.search(path):
        kind = path.rsplit(".", 1)[-1].upper()
        return f"a {kind} file, not a document format the fetch takes"
    if not DOCUMENT.search(path):
        return "not a PDF or Word file"
    return None


def refusal(client, url: str, why: str) -> str | None:
    """None when robots.txt lets us have the file (a question to robots.txt, never a request for it)."""
    return None if client.permits(url) else why


# --- Parliament of Ghana Institutional Repository (DSpace 7) ------------------------------------

REPO = "https://repository.parliament.gh"
REPO_API = f"{REPO}/server/api"
REPO_KINDS = (
    ("BILL", None),  # a later wave
    ("CONSTITUTIONAL", "constitutional_instrument"),
    ("LEGISLATIVE", "legislative_instrument"),
    ("EXECUTIVE", "executive_instrument"),
    ("DECREE", "decree"),
    ("ACT", "act"),
)
NOT_LAW = re.compile(
    r"\breport\b|\bhansard\b|\bindex\b|\bhandbook\b|\bmemorandum\b|\bbudget\b|\bvotes and proceedings\b"
    r"|\border paper\b|\bstatement\b|\bdebates?\b",
    re.I,
)


def community_kind(name: str) -> tuple[bool, str | None]:
    """(known, kind) for a LEGAL STATUTES sub-community by its name; the Bills one is known, kind None."""
    upper = (name or "").upper()
    for word, kind in REPO_KINDS:
        if word in upper:
            return True, kind
    return False, None


def read_repository(client, found, state: dict, log=print, budget=None) -> None:
    community = SOURCES["parliament-repository"]["statutes_community"]
    url = f"{REPO_API}/core/communities/{community}/subcommunities?size=100"
    subs = (_json(client.get(url)).get("_embedded") or {}).get("subcommunities") or []
    if not subs:
        raise SourceStopped(f"LEGAL STATUTES lists no sub-communities at {url}")
    cursor = {}
    for sub in subs:
        known, kind = community_kind(sub.get("name"))
        if not known:
            found.notes.append(
                f"sub-community {sub.get('name')!r} ({sub.get('handle')}) not read: unknown kind"
            )
            continue
        if kind is None:
            found.notes.append(
                f"sub-community {sub.get('name')!r} ({sub.get('handle')}) left out: bills wait for a later wave"
            )
            continue
        page, pages, total, seen = 0, 1, 0, set()
        while page < pages:
            listing = (
                f"{REPO_API}/discover/browses/title/items?scope={sub['uuid']}&size=100&page={page}"
                "&embed=bundles/bitstreams"
            )
            answer = _json(client.get(listing))
            info = answer.get("page") or {}
            pages, total = int(info.get("totalPages") or 0), int(info.get("totalElements") or 0)
            for item in (answer.get("_embedded") or {}).get("items") or []:
                seen.add(item.get("uuid"))
                repository_item(found, client, item, kind, sub, listing)
            page += 1
        cursor[sub.get("name")] = {"total": total, "read": len(seen)}
        if len(seen) != total:
            found.complete = False
            found.notes.append(f"{sub.get('name')}: the repository says {total} items; {len(seen)} were read")
        log(f"parliament-repository: {sub.get('name')}: {len(seen)} of {total} items")
    found.cursor = {"communities": cursor, "items": len(found.items)}


def _values(metadata: dict, key: str) -> list[str]:
    return [clean(v.get("value")) for v in metadata.get(key) or [] if clean(v.get("value"))]


def _bitstreams(client, bundle: dict) -> list[dict]:
    """A bundle's files: those embedded, or (when the embedded page is not all of them) the bundle's
    own listing of them."""
    embedded = (bundle.get("_embedded") or {}).get("bitstreams") or {}
    streams = (embedded.get("_embedded") or {}).get("bitstreams") or []
    total = int((embedded.get("page") or {}).get("totalElements") or len(streams))
    href = ((bundle.get("_links") or {}).get("bitstreams") or {}).get("href")
    if total > len(streams) and href:
        more = _json(client.get(f"{href}?size=100"))
        streams = (more.get("_embedded") or {}).get("bitstreams") or streams
    return streams


def _trimmed(record: dict) -> dict:
    return {k: v for k, v in record.items() if k not in ("_links", "_embedded")}


def repository_item(found, client, item: dict, community: str, sub: dict, listing_url: str) -> None:
    """One repository item: a ledger item per ORIGINAL file (its name, size and MD5, and the size of
    the text the repository extracted from it, which shows whether it has a text layer). The kind is
    the title's own marker (L.I. 2415, C.I. 126, Act 1164) or else its sub-community's."""
    metadata = item.get("metadata") or {}
    first = lambda key: (_values(metadata, key) or [None])[0]  # noqa: E731
    title = first("dc.title") or clean(item.get("name"))
    handle = item.get("handle")
    record_url = first("dc.identifier.uri") or (f"{REPO}/handle/{handle}" if handle else None)
    what = {"handle": handle, "title": title, "community": sub.get("name")}
    if item.get("withdrawn") or item.get("inArchive") is False:
        found.reject("withdrawn or not in the archive", **what)
        return
    why = sane_title(title)
    if why:
        found.reject(why, **what)
        return
    if title_kind(title) == "bill":
        found.reject("a bill: bills wait for a later wave", **what)
        return
    if NOT_LAW.search(title):
        found.reject("not a law by its title (a report, index, statement or debates)", **what)
        return
    alternative = first("dc.title.alternative")
    named, number, mentioned = classify(title, alternative)
    if number and named in INSTRUMENTS and (named != "act" or community in ("act", "decree")):
        kind, type_from = named, "title"
    else:  # no number of its own, or "made under Act 929" in an instrument's title
        kind, type_from = community, "sub-community"
        if named == "act" and number:
            number, mentioned = None, number
    issued = first("dc.date.issued")
    details = {
        "title": title,
        "alternative_title": alternative,
        "number": number,
        "mentions": mentioned,
        "year": title_year(title) or year_in(issued or ""),
        "date_issued": issued,
        "date_accessioned": first("dc.date.accessioned"),
        "authors": _values(metadata, "dc.contributor.author"),
        "publisher": first("dc.publisher"),
        "language": first("dc.language.iso"),
        "subjects": _values(metadata, "dc.subject"),
        "item_type": first("dc.type"),
        "version": version_of(title),
        "handle": handle,
        "community": sub.get("name"),
        "community_handle": sub.get("handle"),
        "type_from": type_from,
        "last_modified": item.get("lastModified"),
    }
    bundles = ((item.get("_embedded") or {}).get("bundles") or {}).get("_embedded", {}).get("bundles") or []
    originals, texts = [], {}
    for bundle in bundles:
        if bundle.get("name") == "ORIGINAL":
            originals += _bitstreams(client, bundle)
        elif bundle.get("name") == "TEXT":
            texts.update({b.get("name"): b.get("sizeBytes") for b in _bitstreams(client, bundle)})
    raw = {"item": _trimmed(item), "files": [_trimmed(b) for b in originals]}
    if not originals:
        found.no_file(kind, details, "the item has no file", record_url=record_url, listing_url=listing_url)
        return
    for stream in originals:
        uuid = stream.get("uuid") or ""
        name = stream.get("name") or ""
        named_file, file_number = instrument_number(name)
        own = details
        if (
            not details.get("number")
            and file_number
            and (named_file == kind or kind in AGREES.get(named_file, ()))
        ):
            own = {**details, "number": file_number, "number_from": "file name"}
        if not re.fullmatch(r"[0-9a-f-]{36}", uuid):
            found.reject("a file without a repository id", **what, file=stream.get("name"))
            continue
        url = f"{REPO_API}/core/bitstreams/{uuid}/content"
        checksum = stream.get("checkSum") or {}
        size = stream.get("sizeBytes")
        file = {
            "name": name,
            "size_bytes": size,
            "checksum": checksum.get("value"),
            "checksum_algorithm": checksum.get("checkSumAlgorithm"),
            "sequence": stream.get("sequenceId"),
            "text_layer_bytes": texts.get(f"{name}.txt"),
            "number": file_number,
            "version": version_of(name),
        }
        found.add(
            url,
            kind,
            {**own, "file": {k: v for k, v in file.items() if v is not None}, "size_bytes": size},
            raw=raw,
            listing_url=listing_url,
            record_url=record_url,
            refused=refusal(client, url, "robots.txt of repository.parliament.gh disallows this file"),
        )


# --- Parliament of Ghana website: the Acts table --------------------------------------------------

PARLIAMENT_ACTS = "https://www.parliament.gh/docs?type=Acts&OT"
PARLIAMENT_FILES = "https://www.parliament.gh/epanel/docs/"  # where the site's showPDF() script opens files
EPANEL_REFUSED = (
    "robots.txt of www.parliament.gh disallows /epanel/, where the site keeps every file: never requested"
)
ACTS_COLUMNS = ["Title", "Laid by", "Laid on", "Gazetted on", "Date of Assent"]
SHOW_PDF = re.compile(r"showPDF\(\s*'((?:[^'\\]|\\.)*)'\s*,\s*'((?:[^'\\]|\\.)*)'")


def read_parliament_acts(client, found, state: dict, log=print, budget=None) -> None:
    soup = _soup(client.get(PARLIAMENT_ACTS))
    table = soup.find("table")
    if table is None:
        raise SourceStopped(f"no table at {PARLIAMENT_ACTS}")
    columns = [clean(th.get_text(" ")) for th in table.find_all("th")]
    if columns[: len(ACTS_COLUMNS)] != ACTS_COLUMNS:
        raise SourceStopped(f"the Acts table's columns changed: {columns}")
    rows = [tr for tr in table.find_all("tr") if tr.find("td")]
    if not rows:
        raise SourceStopped("the Acts table has no rows")
    for tr in rows:
        parliament_act(found, client, tr)
    found.cursor = {"rows": len(rows)}


def parliament_act(found, client, tr) -> None:
    cells = [clean(td.get_text(" ")) for td in tr.find_all("td")] + [""] * 5
    title, laid_by, laid_on, gazetted_on, assented_on = cells[:5]
    why = sane_title(title)
    if why:
        found.reject(why, title=title, raw=fragment(tr))
        return
    kind, number, _ = classify(title)
    if kind == "bill":
        found.reject("a bill, not an Act", title=title)
        return
    shown = SHOW_PDF.search(tr.get("onclick") or "")
    number_from = "title" if number else None
    if not number and shown:
        marked, number = instrument_number(file_name(shown.group(1)))
        number, number_from = (number, "file name") if marked == "act" else (None, None)
    listed = {
        "title": title,
        "number": number,
        "number_from": number_from,
        "year": title_year(title) or year_in(assented_on),
        "laid_by": None if laid_by.lower() in ("nan", "") else laid_by,
        "laid_on": dmy(laid_on),
        "gazetted_on": dmy(gazetted_on),
        "assented_on": dmy(assented_on),
        "dates_as_listed": {"laid_on": laid_on, "gazetted_on": gazetted_on, "assented_on": assented_on},
        "file_title": clean(shown.group(2)) if shown else None,
        "file_path": shown.group(1) if shown else None,
    }
    if not shown or not shown.group(1).strip():
        found.no_file("act", listed, "the row opens no file", listing_url=PARLIAMENT_ACTS)
        return
    url = address(PARLIAMENT_FILES, shown.group(1))
    found.add(
        url,
        "act",
        {**listed, "file_name": file_name(url)},
        raw=fragment(tr),
        listing_url=PARLIAMENT_ACTS,
        refused=refusal(client, url, EPANEL_REFUSED),
    )


# --- Office of the Special Prosecutor: the Constitution PDF ---------------------------------------


def read_osp(client, found, state: dict, log=print, budget=None) -> None:
    """The one file the survey found, never requested: only robots.txt is read, to know whether it
    may be fetched."""
    for seed in SOURCES["osp-constitution"]["seeds"]:
        found.add(
            seed["url"],
            seed["type"],
            seed["listed"],
            listing_url=None,
            refused=refusal(client, seed["url"], "robots.txt of osp.gov.gh disallows this file"),
        )
    found.notes.append("no listing page: the file's address and size come from the survey of 2026-12-05")


# --- Judicial Service: Supreme Court Rules, practice directions -----------------------------------

IMAGES_REFUSED = "robots.txt of judicial.gov.gh disallows /images/: never requested"


def _article(soup):
    return soup.select_one("article.item-page") or soup.select_one("[itemprop=articleBody]") or soup


def read_judicial(client, found, state: dict, log=print, budget=None) -> None:
    pages = SOURCES["judicial-service"]["pages"]
    rules_url = pages["rules"]
    soup = _soup(client.get(rules_url))
    page_title = clean(soup.title.get_text(" ")) if soup.title else ""
    if sane_title(page_title):
        raise SourceStopped(f"the rules page at {rules_url} has no title")
    kept = 0
    for link in _article(soup).find_all("a", href=True):
        url = address(rules_url, link["href"])
        if not DOCUMENT.search(urlsplit(url).path):
            continue
        label = clean(link.get_text(" "))
        why = on_path(url, {"judicial.gov.gh"}, r"^/jsfiles/[^/]+\.pdf$")
        if why:
            found.reject(why, url=url, title=label)
            continue
        found.add(
            url,
            "rules",
            {
                "title": page_title,
                "link_text": label,
                "file_name": file_name(url),
                "page": "supreme court rules",
            },
            raw=fragment(link),
            listing_url=rules_url,
            refused=refusal(client, url, "robots.txt of judicial.gov.gh disallows this file"),
        )
        kept += 1
    if not kept:
        raise SourceStopped(f"no rules file linked at {rules_url}: the page changed")
    directions_url = pages["practice_directions"]
    soup = _soup(client.get(directions_url))
    listed = 0
    for link in _article(soup).find_all("a", href=True):
        url = address(directions_url, link["href"])
        if not DOCUMENT.search(urlsplit(url).path):
            continue
        title = clean(link.get_text(" "))
        why = on_path(url, {"judicial.gov.gh"}, r"^/images/practice_directions/[^/]+\.pdf$") or sane_title(
            title
        )
        if why:
            found.reject(why, url=url, title=title)
            continue
        kind = words_kind(title)
        if kind not in ("practice_direction", "guideline"):
            kind = "practice_direction"
        found.add(
            url,
            kind,
            {
                "title": title,
                "year": title_year(title),
                "file_name": file_name(url),
                "page": "practice directions",
            },
            raw=fragment(link),
            listing_url=directions_url,
            refused=refusal(client, url, IMAGES_REFUSED),
        )
        listed += 1
    if not listed:
        raise SourceStopped(f"no practice directions linked at {directions_url}: the page changed")


# --- Judicial Service: the Constitution as web pages ----------------------------------------------

JUDICIAL_HOSTS = ("judicial.gov.gh",)
HIDDEN = re.compile(r"position\s*:\s*absolute", re.I)
HIDDEN_SIZE = re.compile(r"(?:height|width)\s*:\s*0(?:px)?\b|overflow\s*:\s*hidden", re.I)


def injected_links(article, page_url: str) -> list[dict]:
    """Links in the Constitution's text: it has none of its own, so every link off the site in it is
    injected (most hidden by style)."""
    out = []
    for link in article.find_all("a", href=True):
        url = urljoin(page_url, link["href"])
        host = (urlsplit(url).hostname or "").lower()
        if any(host == h or host.endswith("." + h) for h in JUDICIAL_HOSTS):
            continue
        styles = " ".join(p.get("style") or "" for p in [link, *link.parents] if p is not article)
        out.append(
            {
                "link": url,
                "text": clean(link.get_text(" ")),
                "hidden": bool(HIDDEN.search(styles) and HIDDEN_SIZE.search(styles)),
            }
        )
    return out


def read_judicial_constitution(client, found, state: dict, log=print, budget=None) -> None:
    start = SOURCES["judicial-constitution"]["url"]
    soup = _soup(client.get(start))

    # the Constitution's own menu: of the lists that link the preamble (the site's main navigation and
    # its sub-menus do too), the one with the most pages of the form /index.php/<name>, all of its links
    # being such pages
    def pages_in(ul) -> int:
        hrefs = [a["href"] for a in ul.find_all("a", href=True)]
        own = [h for h in hrefs if re.fullmatch(r"(?:https://judicial\.gov\.gh)?/index\.php/[a-z0-9-]+", h)]
        return len(set(own)) if len(own) == len(hrefs) else 0

    menus = [ul for ul in soup.find_all("ul") if ul.find("a", href=re.compile(r"/index\.php/preamble$"))]
    menu = max(menus, key=pages_in, default=None)
    if menu is not None and pages_in(menu) < 10:
        menu = None
    if menu is None:
        raise SourceStopped(f"the Constitution's menu was not found at {start}")
    pages, seen = [], set()
    for link in menu.find_all("a", href=True):
        url = address(start, link["href"])
        why = on_path(url, {"judicial.gov.gh"}, r"^/index\.php/[a-z0-9-]+$")
        if why or url in seen:
            if why:
                found.reject(why, url=url, title=clean(link.get_text(" ")))
            continue
        seen.add(url)
        pages.append((url, clean(link.get_text(" "))))
    failures = Failures()
    spam = 0
    for order, (url, label) in enumerate(pages, 1):
        if url == start:
            page = soup
        else:
            answer = client.get(url)
            if answer.status != 200:
                found.reject(f"HTTP {answer.status}", url=url, title=label)
                failures.failed(f"HTTP {answer.status} at {url}")
                continue
            failures.ok()
            page = _soup(answer)
        spam += constitution_page(found, page, url, label, order, start)
    if spam:
        found.notes.append(
            f"{spam} links injected into the Constitution's text (spam, mostly hidden by style) were rejected; "
            "the page text needs cleaning and a person's check before use"
        )
    found.cursor = {"pages": len(pages)}


def constitution_page(found, soup, url: str, label: str, order: int, listing_url: str) -> int:
    """One Constitution page as an item (the page is the text); the links injected into it rejected,
    never kept. Returns how many there were."""
    article = soup.select_one("article.item-page")
    if article is None:
        found.reject("no article text on the page", url=url, title=label)
        return 0
    injected = injected_links(article, url)
    for link in injected:
        found.reject("a link injected into the Constitution's text (spam): not kept", url=url, **link)
    heading = article.find("h1")
    work = clean(heading.get_text(" ")) if heading else None
    section = article.find(["h2", "h3"])
    section_text = clean(section.get_text(" ")) if section else ""
    chapter = re.search(r"\bCHAPTER\s+0*(\d+)", clean(article.get_text(" "))[:400], re.I)
    title = f"{work}: {label}" if work else label
    why = sane_title(label)
    if why:
        found.reject(why, url=url, title=label)
        return len(injected)
    found.add(
        url,
        "constitution",
        {
            "title": title,
            "work": work,
            "part": label,
            "chapter": int(chapter.group(1)) if chapter else None,
            "page_heading": section_text[:300] or None,
            "menu_order": order,
            "year": year_in(work or ""),
            "injected_links": len(injected) or None,
            "integrity_warning": "links were injected into this page's text (spam); clean it and have a "
            "person check it before use"
            if injected
            else None,
        },
        raw={"menu_label": label, "h1": work, "first_heading": section_text[:300] or None},
        listing_url=listing_url,
        record_url=url,
    )
    return len(injected)


# --- Bank of Ghana (WordPress REST) ---------------------------------------------------------------

BOG = "https://www.bog.gov.gh"
BOG_FEEDS = (("banking_acts", "act"), ("reg_directives", "directive"), ("notice", "notice"))
BOG_FIELDS = "id,date,modified,slug,link,title,type"
BOG_NOT_LAW = re.compile(
    r"gold coin|(?<!legal )\btender|procure|\bsupply\b|purchase|addendum|vacanc|recruit|annual percentage rate"
    r"|results of .*auction|auction (?:target )?calendar|\bAPR\b|frequently asked|\bFAQs?\b"
    r"|\breport\b|\breports (?:on|for)\b|scam alert|petroleum funds|expression of interest"
    r"|invitation to|request for (?:proposals?|quotations?)|\bforms?\b|\bsale of\b|\bdisposal\b|\bshortlist",
    re.I,
)
DRAFT = re.compile(r"exposure draft|\bdraft\b", re.I)


def read_bog(client, found, state: dict, log=print, budget=None) -> None:
    entries = []
    for feed, default in BOG_FEEDS:
        page, pages = 1, 1
        while page <= pages:
            url = f"{BOG}/wp-json/wp/v2/{feed}?per_page=100&page={page}&_fields={BOG_FIELDS}"
            answer = _ok(client.get(url))
            pages = int(answer.headers.get("x-wp-totalpages") or 1)
            posts = _json(answer)
            entries += [(feed, default, post, url) for post in posts]
            page += 1
        log(f"bog: {feed}: {sum(1 for e in entries if e[0] == feed)} entries")
    failures = Failures()
    pages_read = 0
    for feed, default, post, listing_url in entries:
        record = bog_entry(found, post, feed, default, listing_url)
        if record is None:
            continue
        answer = client.get(record["link"])
        pages_read += 1
        if answer.status != 200:
            found.reject(
                f"the record page answered HTTP {answer.status}", url=record["link"], title=record["title"]
            )
            failures.failed(f"HTTP {answer.status} at {record['link']}")
            continue
        failures.ok()
        bog_files(found, _soup(answer), record, listing_url)
    found.cursor = {
        "entries": len(entries),
        "by_feed": {f: sum(1 for e in entries if e[0] == f) for f, _ in BOG_FEEDS},
        "record_pages_read": pages_read,
    }


BOG_KINDS = (
    "act",
    "legislative_instrument",
    "regulation",
    "directive",
    "guideline",
    "notice",
    "code",
    "rules",
)


def bog_kind(title: str, default: str) -> tuple[str, str | None, str | None]:
    if re.search(r"banking (?:&|and) financial laws", title, re.I):
        return "compilation", None, None
    kind, number, mentioned = classify(title)
    return (kind if kind in BOG_KINDS else default), number, mentioned


def bog_entry(found, post: dict, feed: str, default: str, listing_url: str) -> dict | None:
    """A feed entry, judged on its title before its record page is read: None when it is left out."""
    title = clean((post.get("title") or {}).get("rendered"))
    link = https(post.get("link") or "")
    what = {"url": link, "title": title, "feed": feed}
    why = on_path(link, {"www.bog.gov.gh"}, rf"^/{feed}/[a-z0-9%_-]+/?$") or sane_title(title)
    if why:
        found.reject(why, **what)
        return None
    if BOG_NOT_LAW.search(title):
        found.reject(
            "not a law or regulatory notice (procurement, gold coin price, report, FAQ or form)", **what
        )
        return None
    if DRAFT.search(title):
        found.reject("an exposure draft, not a law in force", **what)
        return None
    kind, number, mentioned = bog_kind(title, default)
    notice = re.search(r"\bNo\.?\s*(\d+)", title) if feed == "notice" else None
    return {
        "link": link,
        "title": title,
        "kind": kind,
        "listed": {
            "title": title,
            "number": number,
            "mentions": mentioned,
            "notice_number": int(notice.group(1)) if notice else None,
            "year": title_year(title),
            "posted": (post.get("date") or "")[:10] or None,
            "modified": post.get("modified"),
            "post_id": post.get("id"),
            "slug": post.get("slug"),
            "feed": feed,
        },
        "raw": post,
    }


def bog_files(found, soup, record: dict, listing_url: str) -> None:
    """The record's own files: the upload links outside the listing grid of other entries beside it."""
    links = [
        a
        for a in soup.find_all("a", href=True)
        if "/wp-content/uploads/" in a["href"] and a.find_parent(class_="jet-listing-grid") is None
    ]
    urls = list(dict.fromkeys(address(record["link"], a["href"]) for a in links))
    if not urls:
        found.no_file(
            record["kind"],
            record["listed"],
            "the record page links no file",
            record_url=record["link"],
            listing_url=listing_url,
        )
        return
    for url in urls:
        why = on_path(url, {"www.bog.gov.gh", "bog.gov.gh"}, r"^/wp-content/uploads/") or document_or_reason(
            url
        )
        if why:
            found.reject(why, url=url, title=record["title"], record_url=record["link"])
            continue
        found.add(
            url,
            record["kind"],
            {**record["listed"], "file_name": file_name(url)},
            raw=record["raw"],
            listing_url=listing_url,
            record_url=record["link"],
        )


# --- Securities and Exchange Commission -----------------------------------------------------------

SEC_FOLDERS = {
    "directives": "directive",
    "guidelines": "guideline",
    "anti-money-laundering": "guideline",
    "circulars": "circular",
    "codes": "code",
}
SEC_KINDS = (*INSTRUMENTS, "regulation", "directive", "guideline", "circular", "code", "rules")
ABOUT_A_LAW = re.compile(r"(?:implementation|report|re\b|notice|circular|application)\b", re.I)
SEC_REFERENCE = re.compile(r"SEC[_ ]DIR[_ ]?(\d{3})[_ ]?(\d{2})[_ ]?(\d{4})", re.I)


def read_sec(client, found, state: dict, log=print, budget=None) -> None:
    for page_name, page_url in SOURCES["sec"]["pages"].items():
        soup = _soup(client.get(page_url))
        links = [a for a in soup.find_all("a", href=True) if "/wp-content/uploads/" in a["href"]]
        if not links:
            raise SourceStopped(f"no files linked at {page_url}: the page changed")
        for link in links:
            sec_item(found, link, page_name, page_url)


def sec_item(found, link, page_name: str, page_url: str) -> None:
    url = address(page_url, link["href"])
    title = clean(link.get_text(" "))
    if not title or re.fullmatch(r"download|click here|here", title, re.I):
        title = _plain(file_name(url))
    why = on_path(url, {"sec.gov.gh", "www.sec.gov.gh"}, r"^/wp-content/uploads/") or sane_title(title)
    why = why or document_or_reason(url)
    if why:
        found.reject(why, url=url, title=title, page=page_name)
        return
    heading = link.find_previous("h2")
    panel = link.find_parent("div", class_="vc_tta-panel")
    period = panel.select_one(".vc_tta-panel-title") if panel is not None else None
    folder = unquote(urlsplit(url).path).rstrip("/").split("/")[-2]
    section = clean(heading.get_text(" ")) if heading else ""
    kind, number, mentioned = classify(title, file_name(url))
    filed = SEC_FOLDERS.get(folder.lower()) or SEC_FOLDERS.get(section.lower())
    if page_name == "laws":
        kind = kind if kind in INSTRUMENTS or kind == "regulation" else "act"
    elif not (kind == "regulation" and not ABOUT_A_LAW.match(title)):
        # a directive, guideline, circular or code, as its folder or section says: an instrument it names
        # ("Implementation of Regulations 14 and 22 of ... LI1728") is one it refers to
        kind, number, mentioned = filed or kind or "circular", None, number or mentioned
    if kind not in SEC_KINDS:
        kind = filed or "circular"
    reference = SEC_REFERENCE.search(file_name(url))
    found.add(
        url,
        kind,
        {
            "title": title,
            "number": number,
            "mentions": mentioned,
            "reference": "/".join(("SEC", "DIR", *reference.groups())) if reference else None,
            "year": title_year(title) or title_year(file_name(url)),
            "page": page_name,
            "section": section or None,
            "period": clean(period.get_text(" ")) if period else None,
            "folder": folder,
            "file_name": file_name(url),
        },
        raw=fragment(link.parent),
        listing_url=page_url,
    )


# --- National Communications Authority ------------------------------------------------------------

NCA_URL = "https://nca.org.gh/regulatory-framework/"
POLICY = re.compile(r"\bpolicy\b|\bstrategy\b", re.I)


def read_nca(client, found, state: dict, log=print, budget=None) -> None:
    soup = _soup(client.get(NCA_URL))
    entries = soup.select("div.vc_tta-panel div.item")
    if not entries:
        raise SourceStopped(f"no entries at {NCA_URL}: the page changed")
    for entry in entries:
        nca_item(found, entry)


def nca_item(found, entry) -> None:
    name = entry.select_one(".job-name") or entry.find(["h3", "h4", "h5"])
    title = clean(name.get_text(" ")) if name else ""
    description = entry.select_one(".job-description")
    link = entry.select_one(".job-button a[href]") or entry.find("a", href=True)
    panel = entry.find_parent("div", class_="vc_tta-panel")
    tab = panel.select_one(".vc_tta-panel-title") if panel is not None else None
    listed = {
        "title": title,
        "description": clean(description.get_text(" ")) if description else None,
        "tab": clean(tab.get_text(" ")) if tab else None,
    }
    if link is None:
        found.no_file(title_kind(title) or "guideline", listed, "no file link", listing_url=NCA_URL)
        return
    url = address(NCA_URL, link["href"])
    why = on_path(url, {"nca.org.gh", "www.nca.org.gh"}, r"^/wp-content/uploads/") or sane_title(title)
    why = why or document_or_reason(url)
    if why:
        found.reject(why, url=url, title=title)
        return
    if POLICY.search(title):
        found.reject("a policy, not a law", url=url, title=title)
        return
    kind, number, mentioned = classify(title, file_name(url))
    if kind in (None, "bill", "constitution", "notice", "circular", "directive"):
        kind = "guideline"
    found.add(
        url,
        kind,
        {
            **listed,
            "number": number,
            "mentions": mentioned,
            "year": title_year(title),
            "file_name": file_name(url),
        },
        raw=fragment(entry),
        listing_url=NCA_URL,
    )


# --- Minerals Commission --------------------------------------------------------------------------


def read_mincom(client, found, state: dict, log=print, budget=None) -> None:
    for page_name, page_url in SOURCES["mincom"]["pages"].items():
        soup = _soup(client.get(page_url))
        links = [
            a
            for a in soup.find_all("a", href=True)
            if "/wp-content/uploads/" in a["href"] and DOCUMENT.search(a["href"])
        ]
        if not links:
            raise SourceStopped(f"no files linked at {page_url}: the page changed")
        for link in links:
            mincom_item(found, link, page_name, page_url)


def mincom_title(link) -> tuple[str, object]:
    """An entry's title and the element it comes from: a flip box's front description (Acts), or the
    words of the column the link sits in (Regulations)."""
    box = link.find_parent(class_="elementor-flip-box")
    if box is not None:
        front = box.select_one(".elementor-flip-box__front .elementor-flip-box__layer__description")
        if front is not None and clean(front.get_text(" ")):
            return clean(front.get_text(" ")), box
    column = link.find_parent(class_="elementor-column") or link.parent
    words = [
        clean(s) for s in column.stripped_strings if not re.fullmatch(r"download\s*(?:>>)?", clean(s), re.I)
    ]
    return clean(" ".join(words)), column


def mincom_item(found, link, page_name: str, page_url: str) -> None:
    url = address(page_url, link["href"])
    title, element = mincom_title(link)
    from_file = _plain(file_name(url))
    why = on_path(url, {"www.mincom.gov.gh", "mincom.gov.gh"}, r"^/wp-content/uploads/") or sane_title(
        title or from_file
    )
    if why:
        found.reject(why, url=url, title=title)
        return
    kind, number, _ = classify(title, from_file)
    kind = kind or ("act" if page_name == "acts" else "regulation")
    if kind not in ("act", "legislative_instrument", "regulation"):
        kind = "act" if page_name == "acts" else "regulation"
    found.add(
        url,
        kind,
        {
            "title": title or from_file,
            "title_from_file": from_file,
            "number": number,
            "year": title_year(title) or title_year(from_file),
            "page": page_name,
            "file_name": file_name(url),
        },
        raw=fragment(element),
        listing_url=page_url,
    )


READERS = {
    "parliament-repository": read_repository,
    "parliament-acts-list": read_parliament_acts,
    "osp-constitution": read_osp,
    "judicial-service": read_judicial,
    "judicial-constitution": read_judicial_constitution,
    "bog": read_bog,
    "sec": read_sec,
    "nca": read_nca,
    "mincom": read_mincom,
}
