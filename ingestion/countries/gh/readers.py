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
    _title_key,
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


# --- wave 2 regulators: what a regulator's listing holds that is not a law ----------------------------

# a publication by its first words ("Report on ...", "Update 4 on Compliance: ...", "Annual Reports")
PUBLICATION_START = re.compile(
    r"^(?:(?:18|19|20)\d\d\s+)?(?:(?:final|annual)\s+)?(?:reports?|update|response|enforcement of|newsletter"
    r"|brochure|magazine)\b",
    re.I,
)
# ... or anywhere in a title that names no kind of law of its own
PUBLICATION_ANY = re.compile(
    r"\bnewsletter\b|\bmagazine\b|\bbrochure\b|\bbusiness outlook\b|\bsuccess story\b|\baction plan\b"
    r"|\bbaseline\b|\bmarket (?:performance|surveillance)\b|\bpolicy measures\b|\baccredited\b.*\blaborator"
    r"|\bresponse to\b|\bupdate (?:\d+ )?on compliance\b|\breports?\.?$",
    re.I,
)
FORM = re.compile(r"\bforms?\b|\breporting format\b|\btemplates?\b", re.I)
MODEL_AGREEMENT = re.compile(r"\bmodel\b.*\bagreement\b", re.I)
MANUAL = re.compile(r"\bmanual\b", re.I)
LAW_KINDS = (*INSTRUMENTS, "constitution", "regulation", "rules", "directive", "guideline", "code", "order")
MADE_LAW = (*INSTRUMENTS, "regulation", "rules")
PUBLICATION = "a report, newsletter or other publication, not a law"


def regulator_kind(
    title: str, also: str | None = None, default: str | None = None
) -> tuple[str | None, str | None, str | None, str | None]:
    """(kind, number, mentioned, why_not): what a regulator's listing entry is by its title (and its file's
    name, `also`), the listing's own kind (`default`) when the title names none; `why_not` when it is not
    a law or a regulator's instrument at all (a report, a form, a model agreement, a bill)."""
    plain = _plain(title)
    kind, number, mentioned = classify(title, also)
    if kind == "code" and MANUAL.search(plain):  # a manual is guidance, not a code
        kind = "guideline"
    if MODEL_AGREEMENT.search(plain):
        return None, None, None, "a model agreement, not a law"
    if PUBLICATION_START.search(plain) or (PUBLICATION_ANY.search(plain) and kind not in LAW_KINDS):
        return None, None, None, PUBLICATION
    if FORM.search(plain) and kind not in MADE_LAW:
        return None, None, None, "a form, template or reporting format, not a law"
    if kind == "bill":
        return None, None, None, "a bill, not a law"
    kind = kind or default
    if kind is None:
        return None, None, None, "the title names no kind of law"
    return kind, number, mentioned, None


def page_base(soup, url: str) -> str:
    """What a page's relative links are relative to: its <base href> (PURC's pages say "../../"), or itself."""
    base = soup.find("base", href=True)
    return urljoin(url, base["href"]) if base is not None else url


def mark_reuploads(items: list[dict], key, order) -> int:
    """Items whose file is the same file uploaded again (the same `key`, e.g. its file's name), kept but
    marked: each after the first (by `order`, its upload) gets listed["reupload_of"], the first's address."""
    groups: dict[str, list[dict]] = {}
    for item in items:
        k = key(item)
        if k:
            groups.setdefault(k, []).append(item)
    marked = 0
    for members in groups.values():
        members.sort(key=order)
        for item in members[1:]:
            item["listed"]["reupload_of"] = members[0]["url"]
            marked += 1
    return marked


def _name_key(name: str | None) -> str | None:
    """A file's name as its letters and digits, case and separators aside ('LI 1935.pdf' as 'li1935pdf')."""
    return re.sub(r"[^a-z0-9]", "", (name or "").lower()) or None


# --- Public Utilities Regulatory Commission --------------------------------------------------------

PURC_HOSTS = {"www.purc.com.gh", "purc.com.gh"}
PURC_MENU = re.compile(r"^/categ/regulatory-framework/subcategories/[a-z0-9-]+$")
PURC_DEFAULTS = {
    "legislative instruments": "legislative_instrument",
    "regulatory orders": "order",
    "guidelines": "guideline",
}
PURC_REFERENCE = re.compile(r"\bPURC\s*[A-Z]{2,5}\s*\d{6}\b")


def read_purc(client, found, state: dict, log=print, budget=None) -> None:
    pages = SOURCES["purc"]["pages"]
    start = pages["legislative instruments"]
    first = _soup(client.get(start))
    listings = [(name, url, PURC_DEFAULTS[name]) for name, url in pages.items()]
    known = set(pages.values())
    for link in first.find_all("a", href=True):  # the regulatory framework menu: an Act per page
        url = address(page_base(first, start), link["href"])
        if not PURC_MENU.search(urlsplit(url).path) or url in known:
            continue
        known.add(url)
        label = clean(link.get_text(" "))
        kind = title_kind(label)
        if kind == "act":
            listings.append((label, url, "act"))
        elif kind == "bill":
            found.reject("a bill's page: bills are not catalogued", url=url, title=label)
        else:
            found.notes.append(f"regulatory framework page {label!r} ({url}) not read: not a law listing")
    for name, url, default in listings:
        soup = first if url == start else _soup(client.get(url))
        body = soup.select_one("div.post-body")
        links = body.find_all("a", href=True) if body is not None else []
        if not links:
            if default == "act":
                listed = {"title": name, "number": classify(name)[1], "year": title_year(name)}
                found.no_file("act", listed, "the Act's page links no file", listing_url=url)
                continue
            raise SourceStopped(f"no files linked at {url}: the page changed")
        for link in links:
            purc_item(found, client, link, name, url, page_base(soup, url), default)
    found.cursor = {"pages": len(listings), "items": len(found.items)}


def purc_item(found, client, link, page_name: str, page_url: str, base: str, default: str) -> None:
    url = address(base, link["href"])
    title = clean(link.get_text(" "))
    why = on_path(url, PURC_HOSTS, r"^/attachment/[^/]+$") or sane_title(title) or document_or_reason(url)
    kind, number, mentioned, not_law = regulator_kind(title, default=default)
    if why or not_law:
        found.reject(why or not_law, url=url, title=title, page=page_name)
        return
    if default == "act" and kind != "act":
        kind, number = "act", None
    elif default == "order":
        kind = "order"  # an order names no other kind ("Regulatory Order to ECG (18-3-2024)")
    dated = re.search(r"\((\d{1,2}-\d{1,2}-(?:19|20)\d\d)\)", title)
    reference = PURC_REFERENCE.search(title)
    date = dmy(dated.group(1)) if dated else None
    found.add(
        url,
        kind,
        {
            "title": title,
            "number": number,
            "mentions": mentioned,
            "reference": re.sub(r"\s+", "", reference.group(0)) if reference else None,
            "year": title_year(re.sub(r"\(\d{1,2}-\d{1,2}-\d{4}\)", " ", title)) or year_in(date or ""),
            "date": date,
            "listing_note": "under review" if re.search(r"\(under review\)", title, re.I) else None,
            "page": page_name,
            "file_name": file_name(url),
        },
        raw=fragment(link.find_parent("h4") or link),
        listing_url=page_url,
        refused=refusal(client, url, "robots.txt of www.purc.com.gh disallows this file"),
    )


# --- Energy Commission (Joomla, Phoca Download) ----------------------------------------------------

EC = "https://www.energycom.gov.gh"
EC_HOSTS = {"www.energycom.gov.gh", "energycom.gov.gh"}
EC_MENU = re.compile(r"^/index\.php/regulation/[a-z0-9-]+$")
EC_CATEGORY = re.compile(r"^/index\.php/regulation/[a-z0-9-]+/category/\d+-[a-z0-9-]+$")
EC_DOWNLOAD = r"^/index\.php/[a-z0-9/-]+\?download=\d+:[a-z0-9-]*$"
EC_DEFAULTS = {"acts": "act", "codes": "code"}
EC_GENERIC = re.compile(r"l\.?\s*i\.?s?|download|file", re.I)  # a slug, not a title ("LIs")
EC_MOST_PAGES = 20  # of one category


def _phoca_details(box) -> tuple[str | None, str | None]:
    """A file box's size and date as listed: in its Details pop-up, or (a box with no link) in the box."""
    values = []
    details = box.select_one(".pd-button-details a")
    if details is not None:
        values = re.findall(r"pd-fl-m\\?'>([^<]+)<", details.get("onmouseover") or "")
    if not values:
        values = [clean(v.get_text(" ")) for v in box.select(".pd-fl-m")]
    values = [clean(v) for v in values] + [None, None]
    return values[0], values[1]


def read_energycom(client, found, state: dict, log=print, budget=None) -> None:
    pages = SOURCES["energycom"]["pages"]
    queue = [(name, url, True) for name, url in pages.items()]
    seen, categories, menu_noted, read = set(), set(), False, 0
    failures = Failures()
    while queue:
        name, url, own = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        page_url, page = url, 0
        while page_url and page < EC_MOST_PAGES:
            answer = client.get(page_url)
            read += 1
            page += 1
            if answer.status != 200 and not own:  # a sub-category the pages link: noted, not a stop
                found.reject(f"HTTP {answer.status}", url=page_url, page=name)
                failures.failed(f"HTTP {answer.status} at {page_url}")
                break
            soup = _soup(answer)
            failures.ok()
            if not menu_noted:  # pages of the Regulation menu this reader does not know
                menu_noted = True
                menu = {
                    address(EC, a["href"]) for a in soup.find_all("a", href=True) if EC_MENU.search(a["href"])
                }
                for other in sorted(menu - set(pages.values())):
                    found.notes.append(f"Regulation menu page {other} not read: not in the source's pages")
            boxes = soup.select("div.pd-filebox")
            if not boxes and name in ("acts", "regulatory instruments", "codes"):
                raise SourceStopped(f"no file boxes at {page_url}: the page changed")
            for box in boxes:
                energycom_item(found, client, box, name, page_url)
            for link in soup.find_all("a", href=True):  # the sub-categories a category links, once each
                sub = urlsplit(address(page_url, link["href"]))
                category = re.search(r"/category/(\d+)-", sub.path)
                if EC_CATEGORY.search(sub.path) and not sub.query and category[1] not in categories:
                    categories.add(category[1])
                    label = clean(link.get_text(" ")) or "sub-category"
                    queue.append((f"{name}: {label}", sub.geturl(), False))
            following = soup.select_one("#pg-pagination a.pagenav[title=Next]")
            page_url = address(page_url, following["href"]) if following is not None else None
        if page_url and page >= EC_MOST_PAGES:
            found.complete = False
            found.notes.append(f"{name}: more than {EC_MOST_PAGES} pages; the rest not read")
    mark_reuploads(
        list(found.items.values()),
        key=lambda i: _name_key(i["listed"].get("file_name")),
        order=lambda i: (int(i["listed"].get("download_id") or 0), i["url"]),
    )
    found.cursor = {"pages_read": read, "items": len(found.items)}


def energycom_item(found, client, box, page_name: str, page_url: str) -> None:
    heading = box.select_one(".pd-title")
    listed_title = clean(heading.get_text(" ")) if heading is not None else ""
    link = box.select_one(".pd-filename a[href]")
    name_box = box.select_one(".pd-filename")
    named = clean((link or name_box).get_text(" ")) if (link or name_box) is not None else ""
    size, date = _phoca_details(box)
    title, title_from = listed_title, "listing"
    if not listed_title or EC_GENERIC.fullmatch(listed_title) or sane_title(listed_title):
        title, title_from = _plain(named), "file name"
    kind, number, mentioned, not_law = regulator_kind(title, named, EC_DEFAULTS.get(page_name))
    # a file's name ("LI1911.pdf") is title enough when it gives the instrument's number
    why = None if title_from == "file name" and number else sane_title(title)
    if why or not_law:
        found.reject(why or not_law, title=title, file=named, page=page_name)
        return
    listed = {
        "title": title,
        "title_from": title_from,
        "listed_title": listed_title if title_from != "listing" else None,
        "number": number,
        "number_from": None if not number else "title" if classify(title)[1] else "file name",
        "mentions": mentioned,
        "year": title_year(title) or title_year(named),
        "size_as_listed": size,
        "uploaded": to_date(date),
        "date_as_listed": date,
        "page": page_name,
        "file_name": named or None,
    }
    if link is None:
        found.no_file(kind, listed, "the file box has no download link", listing_url=page_url)
        return
    url = address(page_url, link["href"])
    download = re.search(r"[?&](download=\d+:[a-z0-9-]*)", url)
    if download:  # the file's own address: its download id, not the listing page it was on ("&start=20")
        url = urlsplit(url)._replace(query=download.group(1)).geturl()
    why = on_path(url, EC_HOSTS, EC_DOWNLOAD)
    why = why or (document_or_reason(f"{EC}/{named}") if named else None)
    if why:
        found.reject(why, url=url, title=title, page=page_name)
        return
    download = re.search(r"download=(\d+):", url)
    found.add(
        url,
        kind,
        {**listed, "download_id": int(download.group(1)) if download else None},
        raw=fragment(box),
        listing_url=page_url,
        refused=refusal(client, url, "robots.txt of www.energycom.gov.gh disallows this file"),
    )


# --- Petroleum Commission (WordPress: the laws page's record and the media feed) -------------------

PETROCOM = "https://petrocom.gov.gh"
PETROCOM_PAGE = f"{PETROCOM}/wp-json/wp/v2/pages?slug=laws-regulations&_fields=id,link,modified,content"
PETROCOM_MEDIA_FIELDS = "id,date,modified,slug,title,source_url,mime_type,media_details,post"
PETROCOM_TABS = {"acts": "act", "regulations": "regulation", "guidelines": "guideline"}
WP_TITLE_COPY = re.compile(r"\s*\((?:\d{1,2}|pdf\.io)\)|-output\b", re.I)  # "(1)", "(pdf.io)", "-output"
WP_COPY = re.compile(r"(?:-\d{1,2}|-output|-pdf\.io_?|_)$", re.I)  # what WordPress and tools append


def read_petrocom(client, found, state: dict, log=print, budget=None) -> None:
    records = _json(client.get(PETROCOM_PAGE))
    if not records:
        raise SourceStopped(f"no laws page record at {PETROCOM_PAGE}")
    record = records[0]
    from bs4 import BeautifulSoup

    content = BeautifulSoup((record.get("content") or {}).get("rendered") or "", "html.parser")
    tabs = content.select(".dsvy-tab-content")
    if not tabs:
        raise SourceStopped(f"the laws page has no tabs at {PETROCOM_PAGE}: the page changed")
    page_link = https(record.get("link") or SOURCES["petrocom"]["url"])
    packages = []
    for tab in tabs:
        heading = tab.select_one(".dsvy-tab-content-title")
        tab_name = clean(heading.get_text(" ")) if heading is not None else ""
        default = PETROCOM_TABS.get(tab_name.lower())
        if default is None:
            found.notes.append(f"laws page tab {tab_name!r} not read: unknown")
            continue
        for card in tab.select(".link-template-default"):
            item = petrocom_package(found, client, card, tab_name, default, page_link)
            if item is not None:
                packages.append(item)
    if not packages:
        raise SourceStopped("the laws page lists no packages: the page changed")
    media, page, pages = [], 1, 1
    while page <= pages:
        url = (
            f"{PETROCOM}/wp-json/wp/v2/media?per_page=100&page={page}&mime_type=application/pdf"
            f"&_fields={PETROCOM_MEDIA_FIELDS}"
        )
        answer = _ok(client.get(url))
        pages = int(answer.headers.get("x-wp-totalpages") or 1)
        total = int(answer.headers.get("x-wp-total") or 0)
        media += [(entry, url) for entry in _json(answer)]
        page += 1
    if total and len(media) != total:  # every page read: WordPress counts attachments it does not serve
        found.notes.append(
            f"the media feed counts {total} PDFs and serves {len(media)} over its {pages} page(s); every page "
            "was read (WordPress's count includes attachments it does not serve to the public)"
        )
    kept = [m for m in (petrocom_media(found, client, e, url, packages) for e, url in media) if m]
    reuploads = mark_reuploads(
        kept,
        key=lambda i: _stem_key(i["listed"].get("file_name")),
        order=lambda i: (i["listed"].get("uploaded") or "", int(i["listed"].get("media_id") or 0)),
    )
    found.cursor = {
        "packages": len(packages),
        "media": len(media),
        "media_kept": len(kept),
        "media_reuploads": reuploads,
        "items": len(found.items),
    }


def _stem_key(name: str | None) -> str | None:
    """A media file's name without what WordPress appends to a name uploaded again ('-1', '-output')."""
    stem = re.sub(r"\.(pdf|docx?)$", "", name or "", flags=re.I)
    while WP_COPY.search(stem):
        stem = WP_COPY.sub("", stem)
    return _name_key(stem)


def petrocom_package(found, client, card, tab_name: str, default: str, page_link: str) -> dict | None:
    """A Download Manager package on the laws page: its download link (without the refresh token the
    page adds to each view) as the address, its package page as the record."""
    title_link = card.select_one(".package-title a[href]")
    title = clean(title_link.get_text(" ")) if title_link is not None else ""
    record_url = https(title_link["href"]) if title_link is not None else None
    button = card.select_one("[data-downloadurl]")
    meta = card.select_one(".text-muted")
    size = re.search(r"([\d.,]+\s*[KMG]?B)\b", clean(meta.get_text(" ")) if meta is not None else "", re.I)
    kind, number, mentioned, not_law = regulator_kind(title, default=default)
    if sane_title(title) or not_law:
        found.reject(sane_title(title) or not_law, url=record_url, title=title, tab=tab_name)
        return None
    listed = {
        "title": title,
        "number": number,
        "mentions": mentioned,
        "year": title_year(title),
        "tab": tab_name,
        "size_as_listed": size.group(1) if size else None,
        "size_warning": "the listing gives 0 KB: the file may be empty"
        if size and not re.sub(r"[^1-9]", "", size.group(1))
        else None,
        "package_page": record_url,
    }
    download = re.search(r"[?&]wpdmdl=(\d+)", button["data-downloadurl"]) if button is not None else None
    if record_url is None or download is None:
        found.no_file(kind, listed, "the package names no download", listing_url=page_link)
        return None
    url = f"{record_url}?wpdmdl={download.group(1)}"
    why = on_path(url, {"petrocom.gov.gh"}, r"^/download/[a-z0-9-]+/\?wpdmdl=\d+$")
    if why:
        found.reject(why, url=url, title=title, tab=tab_name)
        return None
    return found.add(
        url,
        kind,
        {**listed, "package_id": int(download.group(1))},
        raw=fragment(card),
        listing_url=page_link,
        record_url=record_url,
        refused=refusal(client, url, "robots.txt of petrocom.gov.gh disallows this file"),
    )


def petrocom_media(found, client, entry: dict, listing_url: str, packages: list[dict]) -> dict | None:
    """A PDF in the media feed: kept when it is a law or guideline, by its title or file name, or because
    the laws page lists a package of the same title; marked also_on_laws_page when the page lists the same
    instrument (kind and number) or title."""
    title = clean((entry.get("title") or {}).get("rendered"))
    url = https(entry.get("source_url") or "")
    name = file_name(url)
    size = (entry.get("media_details") or {}).get("filesize")
    what = {"url": url, "title": title, "feed": "media"}
    why = on_path(url, {"petrocom.gov.gh"}, r"^/wp-content/uploads/") or sane_title(title or name)
    why = why or document_or_reason(url)
    if why:
        found.reject(why, **what)
        return None
    by_title = {_title_key(p["listed"]["title"]): p for p in packages}
    same = by_title.get(_title_key(_plain(WP_TITLE_COPY.sub("", title))))
    kind, number, mentioned, not_law = regulator_kind(title, name, same["type"] if same else None)
    if not_law:
        found.reject(not_law, **what)
        return None
    if same is None and number:
        same = next((p for p in packages if (p["type"], p["listed"].get("number")) == (kind, number)), None)
    return found.add(
        url,
        kind,
        {
            "title": title,
            "title_from": "media title (the file's name)",
            "number": number,
            "mentions": mentioned,
            "year": title_year(title) or title_year(name),
            "uploaded": (entry.get("date") or "")[:10] or None,
            "modified": entry.get("modified"),
            "media_id": entry.get("id"),
            "size_bytes": size,
            "size_warning": f"the feed gives {size} bytes: the file may be empty or broken"
            if isinstance(size, int) and size < 10000
            else None,
            "file_name": name,
            "also_on_laws_page": same["url"] if same else None,
        },
        raw=entry,
        listing_url=listing_url,
        refused=refusal(client, url, "robots.txt of petrocom.gov.gh disallows this file"),
    )


# --- National Insurance Commission (the site's Strapi data interface) ------------------------------

NIC_API = "https://api.nic.gov.gh/api"
NIC_FEED = (
    f"{NIC_API}/regulatory-docs?pagination%5Bpage%5D={{page}}&pagination%5BpageSize%5D=100&populate=file"
    "&sort=publishedAt%3Adesc"
)
NIC_KINDS = {"Act": "act", "Directive": "directive", "Guideline": "guideline", "Circular": "circular"}
NIC_KINDS["Framework"] = "guideline"  # "the supervisory frameworks that underpin how the Commission assesses"
NIC_NOT_LAW = {
    "Licence requirement",
    "Licence application form",
    "Fit and proper form",
    "Consent form",
    "Form",
    "Fee schedule",
}
NIC_SIGNED = (
    "the feed gives this file only through a signed link whose token expires; the address is that link "
    "without its token: a fetch needs a fresh link from the feed"
)


def read_nic(client, found, state: dict, log=print, budget=None) -> None:
    act_page = SOURCES["nic"]["pages"]["insurance act"]
    soup = _soup(client.get(act_page))
    heading = soup.find("h1")
    act_title = clean(heading.get_text(" ")) if heading is not None else ""
    public = {}  # the copies the site's pages link openly, by file name
    for link in soup.find_all("a", href=True):
        url = https(link["href"])
        if urlsplit(url).hostname == "nicsws.blob.core.windows.net" and DOCUMENT.search(urlsplit(url).path):
            public[file_name(url)] = url
            label = clean(link.select_one("span span").get_text(" ") if link.select_one("span span") else "")
            kind, number, _ = classify(act_title or label)
            found.add(
                url,
                "act" if kind == "act" else kind or "act",
                {
                    "title": act_title or label,
                    "link_text": label or None,
                    "number": number,
                    "year": title_year(act_title or label),
                    "file_name": file_name(url),
                    "page": "insurance act",
                },
                raw=fragment(link),
                listing_url=act_page,
                refused=refusal(
                    client, url, "robots.txt of nicsws.blob.core.windows.net disallows this file"
                ),
            )
    docs, page, pages, total = [], 1, 1, 0
    while page <= pages:
        url = NIC_FEED.format(page=page)
        answer = _json(client.get(url))
        info = (answer.get("meta") or {}).get("pagination") or {}
        pages, total = int(info.get("pageCount") or 0), int(info.get("total") or 0)
        docs += [(doc, url) for doc in answer.get("data") or []]
        page += 1
    if len({d.get("id") for d, _ in docs}) != total:
        found.complete = False
        found.notes.append(
            f"the feed says {total} documents; {len({d.get('id') for d, _ in docs})} were read"
        )
    kept = [i for i in (nic_doc(found, client, doc, url, public) for doc, url in docs) if i]
    mark_reuploads(
        kept,
        key=lambda i: _name_key(i["listed"].get("file_name")),
        order=lambda i: (i["listed"].get("published") or "", int(i["listed"].get("doc_id") or 0)),
    )
    found.cursor = {"documents": total, "items": len(found.items)}


def nic_doc(found, client, doc: dict, listing_url: str, public: dict) -> dict | None:
    title = clean(doc.get("title"))
    doc_type = clean(doc.get("docType"))
    what = {"title": title, "doc_type": doc_type, "slug": doc.get("slug")}
    if doc_type in NIC_NOT_LAW:
        found.reject(f"a {doc_type.lower()}, not a law", **what)
        return None
    kind = NIC_KINDS.get(doc_type)
    why = sane_title(title) or (None if kind else f"a document type this reader does not know ({doc_type})")
    if why:
        found.reject(why, **what)
        return None
    _, number, mentioned = classify(title)
    file = doc.get("file") or {}
    signed = file.get("url") or doc.get("fileUrl") or ""
    name = file.get("name")
    listed = {
        "title": title,
        "doc_type": doc_type,
        "number": number if kind == "act" else None,
        "mentions": mentioned or (number if kind != "act" else None),
        "year": title_year(title),
        "reference": clean(doc.get("reference")) or None,
        "summary": clean(doc.get("summary")) or None,
        "effective_date": to_date(doc.get("effectiveDate")),
        "published": (doc.get("publishedAt") or "")[:10] or None,
        "category": doc.get("category"),
        "doc_id": doc.get("id"),
        "document_id": doc.get("documentId"),
        "slug": doc.get("slug"),
        "file_name": name,
        "file_hash": file.get("hash"),
        "size_kb": file.get("size") or doc.get("fileSizeKb"),
    }
    if not signed:
        found.no_file(kind, listed, "the document has no file", listing_url=listing_url)
        return None
    parts = urlsplit(urljoin(NIC_API, signed))
    stable = parts._replace(query="", fragment="").geturl()
    copy = public.get(f"{file.get('hash')}{file.get('ext') or ''}")
    url = copy or stable
    why = on_path(stable, {"api.nic.gov.gh"}, r"^/api/documents/[^/]+$") or document_or_reason(stable)
    if why:
        found.reject(why, url=stable, **what)
        return None
    if not copy:  # the token (in the raw record) changes daily: never in the address or what is listed
        listed["signed_link"] = NIC_SIGNED
        if doc.get("documentId"):  # where the fetch asks for a fresh link, just before it downloads
            listed["renew"] = {
                "feed": f"{NIC_API}/regulatory-docs?filters%5BdocumentId%5D%5B%24eq%5D={doc['documentId']}"
                "&populate=file",
                "at": ["data", 0, "file", "url"],
                "base": NIC_API,
            }
    return found.add(
        url,
        kind,
        listed,
        raw=doc,
        listing_url=listing_url,
        alternates=[stable] if copy else None,
        refused=refusal(client, url, f"robots.txt of {urlsplit(url).hostname} disallows this file"),
    )


# --- wave 3, banking and fintech: FIC, NPRA, the Collateral Registry, and single files --------------

# a title whose head is a kind of rule made under an Act ("Rules for Effective Implementation of Act 1052"):
# that kind, the Act only mentioned (classify reads "Act 1052" as the title's own number)
HEAD_KIND = re.compile(
    r"^(?:the\s+)?(?:(?:bog|bank of ghana)\s+)?(rules|regulations|guidelines|directives?|notices?)\b", re.I
)
HEAD_KINDS = {"rules": "rules", "regulations": "regulation", "guidelines": "guideline"}
NOT_A_TEXT = re.compile(
    r"\buser (?:manual|guide)\b|\bsystem (?:manual|user guide)\b|\bfaq|\bfrequently asked\b"
    r"|\b(?:quarterly|annual)\s+(?:report|brief)|\breports?\b|\bbroadcast message\b|\brisk assessment\b"
    r"|\btypology\b|\bpolicy\b|\btemplate\b",
    re.I,
)

NOT_A_TEXT_REASON = "a manual, FAQ, report, policy or template, not a law"


def banking_kind(
    title: str, name: str | None = None, default: str | None = None
) -> tuple[str | None, str | None, str | None, str | None]:
    """(kind, number, mentioned, why_not) of a banking regulator's entry: regulator_kind, with a head kind
    word naming the kind ("Rules for ... of Act 1052" are rules that mention Act 1052), manuals, FAQs,
    reports and policies rejected, and the file's name read for the kind when the words name none."""
    for text in (title, _plain(name or "")):
        if text and NOT_A_TEXT.search(_plain(text)):
            return None, None, None, NOT_A_TEXT_REASON
    kind, number, mentioned, not_law = regulator_kind(title, name, default)
    head = HEAD_KIND.search(_plain(title))
    if head:
        word = head.group(1).lower()
        kind = HEAD_KINDS.get(word) or ("directive" if word.startswith("directive") else "notice")
        if number and number.startswith("Act "):
            number, mentioned = None, number
        not_law = None
    if not_law and name:  # the words name no kind: the file's name may ("BOG-Notice-...-Enforcement.pdf")
        kind, named_number, named_mentioned, not_law_named = regulator_kind(_plain(name), None, default)
        if not not_law_named:
            if named_number and named_number.startswith("Act ") and kind != "act":
                named_number, named_mentioned = None, named_number
            return kind, named_number, classify(title)[2] or named_mentioned, None
    return kind, number, mentioned, not_law


FIC = "https://fic.gov.gh"
FIC_PAGE = f"{FIC}/relevant-laws.html"


def read_fic(client, found, state: dict, log=print, budget=None) -> None:
    soup = _soup(client.get(FIC_PAGE))
    cards = soup.select("div.resource-card")
    if not cards:
        raise SourceStopped(f"no document cards at {FIC_PAGE}: the page changed")
    for card in cards:
        heading = card.select_one("h3, h4")
        title = clean(heading.get_text(" ")) if heading is not None else ""
        about = card.select_one("p")
        link = card.select_one("a[href]")
        if link is None:
            found.reject("the card links no file", title=title)
            continue
        url = address(FIC_PAGE, link["href"])
        kind, number, mentioned, not_law = banking_kind(title, file_name(url))
        # a title that is an instrument's number alone ("E. I. 2") is title enough
        why = on_path(url, {"fic.gov.gh"}, r"^/assets/publications/[^/]+$") or document_or_reason(url)
        why = why or not_law or (None if number else sane_title(title))
        if why:
            found.reject(why, url=url, title=title)
            continue
        found.add(
            url,
            kind,
            {
                "title": title,
                "about": clean(about.get_text(" ")) if about is not None else None,
                "number": number,
                "mentions": mentioned,
                "year": title_year(title) or title_year(file_name(url)),
                "file_name": file_name(url),
            },
            raw=fragment(card),
            listing_url=FIC_PAGE,
            refused=refusal(client, url, "robots.txt of fic.gov.gh disallows this file"),
        )
    found.cursor = {"cards": len(cards), "items": len(found.items)}


NPRA = "https://npra.gov.gh"
NPRA_FILES = r"^/public/documents/[^/]+$"
NPRA_DEFAULTS = {"act": "act", "regulations": "regulation", "guidelines": "guideline"}
NPRA_ENTRY = re.compile(r"^/regulations/guidelines/[a-z0-9-]+/?$")
NPRA_MOST_PAGES = 10  # of the guidelines list (10 entries a page)
PDF_MARK = re.compile(r"\s*\((?:pdf|docx?)\)\s*$", re.I)


def npra_files(soup) -> list:
    """The file links of a page's table of files (the article's, not the sidebar's annual report)."""
    return [a for a in soup.select("table a[href]") if clean(a.get_text(" "))]


def read_npra(client, found, state: dict, log=print, budget=None) -> None:
    pages = SOURCES["npra"]["pages"]
    for name in ("act", "regulations"):
        soup = _soup(client.get(pages[name]))
        links = npra_files(soup)
        if not links:
            raise SourceStopped(f"no files listed at {pages[name]}: the page changed")
        for link in links:
            npra_item(found, client, link, clean(link.get_text(" ")), name, pages[name], None)
    entries, page_url, read = [], pages["guidelines"], 0
    while page_url and read < NPRA_MOST_PAGES:
        soup = _soup(client.get(page_url))
        read += 1
        before = len(entries)
        for link in soup.select("h5 a[href]"):
            url = address(page_url, link["href"])
            if NPRA_ENTRY.search(urlsplit(url).path) and url not in {u for u, _, _ in entries}:
                entries.append((url, clean(link.get_text(" ")), page_url))
        following = next(
            (a for a in soup.select("a.page-link[href]") if clean(a.get_text(" ")).lower() == "next"), None
        )
        target = address(page_url, following["href"]).split("#")[0] if following is not None else None
        page_url = target if target and len(entries) > before and target != page_url else None
    if not entries:
        raise SourceStopped(f"no guidelines listed at {pages['guidelines']}: the page changed")
    if page_url:
        found.complete = False
        found.notes.append(f"guidelines: more than {NPRA_MOST_PAGES} pages; the rest not read")
    failures = Failures()
    for url, label, listed_on in entries:
        answer = client.get(url)
        if answer.status != 200:  # one entry's page: rejected and noted, three in a row stop the source
            found.reject(f"HTTP {answer.status} at the entry's page", url=url, title=label, page="guidelines")
            found.complete = False
            failures.failed(f"HTTP {answer.status} at {url}")
            continue
        failures.ok()
        soup = _soup(answer)
        heading = soup.select_one("article h1") or soup.select_one("h1")
        title = clean(heading.get_text(" ")) if heading is not None else label
        links = npra_files(soup)
        if not links:
            kind = banking_kind(title, None, "guideline")[0] or "guideline"
            found.no_file(
                kind,
                {"title": title, "page": "guidelines"},
                "the entry's page lists no file",
                listing_url=listed_on,
                record_url=url,
            )
            continue
        for link in links:  # several files on one entry's page: each by its own words
            npra_item(found, client, link, title, "guidelines", listed_on, url, several=len(links) > 1)
    found.cursor = {"guideline_pages": read, "guidelines": len(entries), "items": len(found.items)}


def npra_item(
    found, client, link, title: str, page_name: str, listing_url: str, record_url, several: bool = False
) -> None:
    url = address(listing_url, link["href"])
    label = re.sub(r"^download\s+", "", PDF_MARK.sub("", clean(link.get_text(" "))), flags=re.I)
    entry = PDF_MARK.sub("", title)
    title = label if several and not sane_title(label) else entry
    title = re.sub(r"^final\s*[-–]\s*", "", title, flags=re.I)
    what = {"url": url, "title": title, "page": page_name}
    kind, number, mentioned, not_law = banking_kind(title, file_name(url), NPRA_DEFAULTS[page_name])
    why = on_path(url, {"npra-live.s3.amazonaws.com"}, NPRA_FILES) or document_or_reason(url)
    why = why or not_law or sane_title(title)
    if why:
        found.reject(why, **what)
        return
    found.add(
        url,
        kind,
        {
            "title": title,
            "link_text": label if label != title else None,
            "entry": entry if record_url and entry != title else None,
            "number": number,
            "mentions": mentioned,
            "year": title_year(title) or title_year(file_name(url)),
            "page": page_name,
            "file_name": file_name(url),
        },
        raw=fragment(link.find_parent("tr") or link),
        listing_url=listing_url,
        record_url=record_url,
        refused=refusal(client, url, "robots.txt of npra-live.s3.amazonaws.com disallows this file"),
    )


COLLATERAL = "https://www.collateralregistry.gov.gh/"
COLLATERAL_FILES = r"^/crghomefinal/docs/[^/]+$"
GENERIC_LINK = re.compile(r"^(?:read more|download|click here|here|view|faq'?s?)?$", re.I)


def read_collateral_registry(client, found, state: dict, log=print, budget=None) -> None:
    soup = _soup(client.get(COLLATERAL))
    links: dict[str, list] = {}
    for link in soup.find_all("a", href=True):
        url = address(COLLATERAL, link["href"])
        if "/crghomefinal/docs/" in urlsplit(url).path:
            links.setdefault(url, []).append(link)
    if not links:
        raise SourceStopped(f"no document links at {COLLATERAL}: the page changed")
    for url, elements in links.items():
        texts = [clean(a.get_text(" ")) for a in elements]
        named = [t for t in texts if not GENERIC_LINK.match(t)]
        title, title_from = (max(named, key=len), "link text") if named else ("", "")
        if not title:  # a news slide's "Read More": its heading
            box = elements[0].find_parent(["div", "li"])
            heading = box.find(["h2", "h3", "h4", "h5"]) if box is not None else None
            title, title_from = (
                (clean(heading.get_text(" ")), "heading beside the link") if heading else ("", "")
            )
        what = {"url": url, "title": title}
        kind, number, mentioned, not_law = banking_kind(title, file_name(url))
        why = on_path(url, {"www.collateralregistry.gov.gh"}, COLLATERAL_FILES) or document_or_reason(url)
        why = why or not_law or sane_title(title)
        if why:
            found.reject(why, **what)
            continue
        found.add(
            url,
            kind,
            {
                "title": title,
                "title_from": title_from,
                "also_named": sorted(set(named) - {title}) or None,
                "number": number,
                "mentions": mentioned,
                "year": title_year(title) or title_year(file_name(url)),
                "file_name": file_name(url),
            },
            raw=fragment(elements[0].parent),
            listing_url=COLLATERAL,
            refused=refusal(client, url, "robots.txt of www.collateralregistry.gov.gh disallows this file"),
        )
    found.cursor = {"links": len(links), "items": len(found.items)}


def read_seeds(source_id: str):
    """A source of single files the survey found (no listing page read): only robots.txt is read, to know
    whether each may be fetched; the files themselves are never requested."""

    def reader(client, found, state: dict, log=print, budget=None) -> None:
        source = SOURCES[source_id]
        for seed in source["seeds"]:
            host = urlsplit(seed["url"]).hostname
            found.add(
                seed["url"],
                seed["type"],
                seed["listed"],
                listing_url=None,
                record_url=seed["listed"].get("record_page"),
                refused=refusal(client, seed["url"], f"robots.txt of {host} disallows this file"),
            )
        found.notes.append(
            "no listing page read: each file's address and size come from the survey of 2026-12-08"
        )

    reader.__name__ = f"read_{source_id.replace('-', '_')}"
    return reader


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
    "purc": read_purc,
    "energycom": read_energycom,
    "petrocom": read_petrocom,
    "nic": read_nic,
    "fic": read_fic,
    "npra": read_npra,
    "collateral-registry": read_collateral_registry,
    "gdpc": read_seeds("gdpc"),
    "csa": read_seeds("csa"),
}
