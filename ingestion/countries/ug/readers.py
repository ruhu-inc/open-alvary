"""How each Ugandan source's listing is read (ingestion.countries.ug). A reader asks only for listing
pages, data feeds and robots.txt, never a document; it records each listed document once, with what
its listing says normalised ("listed") and the source's own record ("raw"), and logs what it leaves out
and why. A file under a path robots.txt disallows is listed as refused and never requested; a text
behind a subscription is recorded without a file and its address is never requested."""

import re
from urllib.parse import parse_qs, quote, urljoin, urlsplit

from ingestion import polite
from ingestion.catalogue_engine import (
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

# --- what a Ugandan title says ---------------------------------------------------------------------

_NO_LETTER = r"(?<![A-Za-z])"
_YEAR = r"((?:18|19|20)\d\d)"
SI_NUMBER = re.compile(
    _NO_LETTER
    + r"(?:S\s*\.?\s*I\b\s*\.?|Statutory\s+Instruments?)\s*,?\s*(?:N[oO0]\s*\.?\s*)?(\d{1,4})(?!\d)(?!\s*[–-]\s*\d)"
    r"(?:\s*(?:of|/)\s*" + _YEAR + r")?",
    re.I,
)
INSTRUMENT_NUMBER = re.compile(
    _NO_LETTER + r"Instrument\s*,?\s*N[oO0]\s*\.?\s*(\d{1,4})(?!\d)(?:\s*(?:of|/)\s*" + _YEAR + r")?", re.I
)
ACT_NUMBER = re.compile(
    _NO_LETTER
    + r"Act\s*,?\s*(?:N[oO0]\s*\.?\s*(\d{1,3})(?!\d)\s*(?:of|/)\s*"
    + _YEAR
    + r"|(\d{1,3})\s*/\s*"
    + _YEAR
    + r")",
    re.I,
)
CAP_NUMBER = re.compile(_NO_LETTER + r"(?:Cap|Chapter)\s*\.?\s*(\d{1,3}[A-Z]?)(?![\dA-Za-z])", re.I)
UNDER = re.compile(r"\b(?:made\s+)?under\b|\bpursuant to\b|\bissued under\b", re.I)
# what each kind of number may number (a number in a title of another kind is a reference to it)
NUMBERS = {
    "statutory_instrument": {
        None,
        "statutory_instrument",
        "regulation",
        "rules",
        "order",
        "practice_direction",
    },
    "act": {None, "act", "constitutional_amendment"},
}
MADE_LAW = (
    "act",
    "constitution",
    "constitutional_amendment",
    "statutory_instrument",
    "regulation",
    "rules",
    "order",
)
MADE_LAW += ("practice_direction",)


def _plain(text: str) -> str:
    """A title or file name with its separators as spaces ('S.I.-No.-22-of-2024.pdf')."""
    text = re.sub(r"\.(pdf|docx?|zip|xlsx?)$", "", text or "", flags=re.I)
    return " ".join(re.sub(r"[_+]|(?<=[A-Za-z0-9.])-(?=[A-Za-z0-9])", " ", text).split())


def instrument_number(text: str) -> tuple[str | None, str | None, str | None, int | None]:
    """(kind, number as printed, its digits, its year) of the first number a title gives:
    'Act No. 8 of 2026' -> ('act', 'Act No. 8 of 2026', '8', 2026); 'S.I. No. 12 of 2024' ->
    ('statutory_instrument', 'S.I. No. 12 of 2024', '12', 2024); 'Cap. 222' -> ('act', 'Cap. 222',
    '222', None). Printed in one form whatever the spelling ('SI N0 73 of 2025', 'Act, No.5 of 2019')."""
    plain = _plain(text)
    m = SI_NUMBER.search(plain)
    if m:
        n, y = str(int(m.group(1))), int(m.group(2)) if m.group(2) else None
        return "statutory_instrument", f"S.I. No. {n}" + (f" of {y}" if y else ""), n, y
    m = INSTRUMENT_NUMBER.search(plain)
    if m:
        n, y = str(int(m.group(1))), int(m.group(2)) if m.group(2) else None
        return "statutory_instrument", f"Instrument No. {n}" + (f" of {y}" if y else ""), n, y
    m = ACT_NUMBER.search(plain)
    if m:
        n, y = str(int(m.group(1) or m.group(3))), int(m.group(2) or m.group(4))
        return "act", f"Act No. {n} of {y}", n, y
    m = CAP_NUMBER.search(plain)
    if m:
        return "act", f"Cap. {m.group(1).upper()}", m.group(1).upper(), None
    return None, None, None, None


def cap_of(text: str) -> str | None:
    m = CAP_NUMBER.search(_plain(text))
    return m.group(1).upper() if m else None


def title_year(text: str) -> int | None:
    """The year a title names, not counting its numbers' years ('Regulations, 2023 (S.I. No. 5 of 2024)'
    is 2023); the number's year when the title names no other."""
    plain = _plain(text)
    bare = CAP_NUMBER.sub(" ", ACT_NUMBER.sub(" ", INSTRUMENT_NUMBER.sub(" ", SI_NUMBER.sub(" ", plain))))
    return year_in(bare) or instrument_number(plain)[3]


KIND_WORDS = (
    ("regulatory_notice", r"\bregulatory notices?\b"),
    ("practice_direction", r"\bpractice directions?\b"),
    ("statutory_instrument", r"\binstruments?\b"),
    ("regulation", r"\bregulations?\b|\bregulatns\b"),
    ("rules", r"\brules\b"),
    ("order", r"\borders?\b"),
    ("directive", r"\bdirectives?\b"),
    ("circular", r"\bcirculars?\b"),
    (
        "guideline",
        r"\bguidelines?\b|\bguidance\b|\bguide\b|\bframework\b|\bstandards?\s+(?:for|on|of)\b|\bstandards\b|\bmanual\b|\bcode\b",
    ),
    ("act", r"\bacts?\b"),
)
COMPLEMENT = re.compile(r"\s(?:on|for|to|regarding|concerning|in respect of)\s", re.I)


def words_kind(title: str) -> str | None:
    """The kind of document a title names in words: the last kind word of its head (before 'on', 'for',
    'to' ...), qualifiers in brackets aside ('(Rules and Methods ...) Regulations' is regulations)."""
    plain = _plain(title).lower()
    if re.search(r"\bbills?\b", plain) and not re.search(r"\bacts?\b", plain):
        return "bill"
    if re.search(r"\bpractice\)?\s*directions?\b", plain):  # '... (Practice) Directions, 2019'
        return "practice_direction"
    if (
        re.search(r"\bconstitution(?:al)?\b", plain)
        and re.search(r"\bamendment\b", plain)
        and re.search(r"\bact\b", plain)
    ):
        return "constitutional_amendment"
    if re.search(r"\bconstitution\b", plain) and not re.search(r"\bacts?\b", plain):
        return "constitution"
    outer = re.sub(r"\([^)]*\)", " ", plain)
    for part in (COMPLEMENT.split(outer, maxsplit=1)[0], outer):
        found = []
        for kind, pattern in KIND_WORDS:
            found += [(m.start(), kind) for m in re.finditer(pattern, part)]
        if found:
            return max(found)[1]
    return None


DRAFT = re.compile(r"\bdrafts?\b|\bpublic exposure\b|\bproposed\b|\bconsultation\b|\bfor comments?\b", re.I)
NOT_LAW = re.compile(
    r"\breports?\b|\btemplates?\b|\bforms?\b|\bchecklist\b|\blist of\b|\blists?\b|\bcompilation notes?\b"
    r"|\breturns?\b|\bbulletin\b|\bnewsletter\b|\bpress release\b|\badvert\w*\b|\bjob\b|\bvacanc\w*\b"
    r"|\btender\w*\b|\bbidders?\b|\bstrategic plan\b|\bimplementation plan\b|\broadmap\b|\bremarks\b"
    r"|\bspeech\b|\bvideo\b|\bprivacy notice\b|\bminutes\b|\bapplication\b|\brequirements for\b"
    r"|\bpolicy\b|\bstrategy\b|\bprojects?\b|\bxlw\b|\btable of allocation\b|\binstruction notes?\b"
    r"|\bsurvey\b|\binvitation\b|\bworkshop\b|\bresponse to\b",
    re.I,
)
# a note on a law, or a numbered form, whatever kind of law its title names
COMMENTARY = re.compile(r"\bimplications\b|\bareas for amendment\b|^form\s*\d", re.I)
CASE = re.compile(
    r"\bv(?:s|ersus)?\.?\s|\bdecisions? (?:on|of|in)\b|\bdetermination\b|\bruling\b|\bjudgm?ents?\b", re.I
)


def classify(title: str, also: str | None = None) -> tuple[str | None, str | None, str | None]:
    """(kind, number, mentioned): the kind a title names, its own number (from the title, or else from
    `also`, its file's name), and a number it only refers to ('Guidelines under Act No. 3 of 2019')."""
    own, *reference = UNDER.split(title, maxsplit=1)
    words = words_kind(own)
    marked, number, _, _ = instrument_number(own)
    mentioned = instrument_number(reference[0])[1] if reference else None
    if not number and also:
        marked, number, _, _ = instrument_number(also)
    if marked and words not in NUMBERS[marked]:
        return words, None, number or mentioned
    if marked == "statutory_instrument" and words in (None, "regulation", "order", "statutory_instrument"):
        return "statutory_instrument", number, mentioned
    return words or marked, number, mentioned


def regulator_kind(
    title: str, also: str | None = None, default: str | None = None
) -> tuple[str | None, str | None, str | None, str | None]:
    """(kind, number, mentioned, why_not): what a listing entry is by its title (and its file's name,
    `also`), the listing's own kind (`default`) when the title names none; `why_not` when it is not a
    law or a regulator's instrument at all (a draft, a report, a form, a decision in a case, a bill)."""
    plain = _plain(title)
    kind, number, mentioned = classify(title, also)
    if DRAFT.search(plain):
        return None, None, None, "a draft or consultation paper, not a law as made"
    if COMMENTARY.search(plain):
        return None, None, None, "a commentary on a law or a form, not a law"
    if kind == "bill":
        return None, None, None, "a bill, not a law"
    if CASE.search(plain) and kind not in MADE_LAW:
        return None, None, None, "a decision in a case, not a law (decisions wait for a privacy policy)"
    if NOT_LAW.search(plain) and kind not in MADE_LAW:
        return None, None, None, "a report, form, list, advert or other publication, not a law"
    kind = kind or default
    if kind is None:
        return None, None, None, "the title names no kind of law"
    return kind, number, mentioned, None


def address(base: str, href: str) -> str:
    """A link as an address: made absolute, https, and its path's spaces and other unsafe characters
    escaped (what is escaped already is kept)."""
    url = https(urljoin(base, (href or "").strip()))
    parts = urlsplit(url)
    path = re.sub(r"/{2,}", "/", quote(parts.path, safe="/%:@!$&'()*+,;=-._~"))
    return parts._replace(path=path).geturl()


DOCUMENT = re.compile(r"\.(pdf|docx?)$", re.I)


def refusal(client, url: str) -> str | None:
    """None when robots.txt lets us have the file (a question to robots.txt, never a request for it)."""
    host = urlsplit(url).hostname
    return None if client.permits(url) else f"robots.txt of {host} disallows this file: never requested"


def get(client, url: str):
    """A listing request; a host whose robots.txt could not be read at all (no answer, or a TLS
    failure such as a certificate chain the host sends incomplete) stops the source with that reason,
    not as a robots.txt refusal of the page."""
    try:
        return client.get(url)
    except polite.Disallowed as error:
        robots = (getattr(client, "robots", None) or {}).get((urlsplit(url).hostname or "").lower())
        note = getattr(robots, "note", "") if robots is not None else ""
        if note.startswith("robots.txt unreachable"):
            raise SourceStopped(f"{urlsplit(url).hostname} could not be reached: {note}") from error
        raise


GENERIC = re.compile(r"^(?:|download|click here|here|view|read more|pdf|open|the act|file|link)$", re.I)


def _best_title(texts: list[str], url: str) -> tuple[str, str, str | None]:
    """(title, where it came from, the link's own words when the title is not them): the most telling of
    a file's link texts, or its file name when they are generic or short and the name says more."""
    named = _plain(file_name(url))
    texts = [t for t in dict.fromkeys(clean(t) for t in texts) if not GENERIC.match(t)]
    best = max(texts, key=len) if texts else ""
    if len(best.split()) < 3 and len(named.split()) > len(best.split()):
        return named, "file name", best or None
    return best, "link text", None


def _conflict(title: str, url: str) -> bool:
    """Whether a link's words give another number than its file's name (a link labelled with the
    instrument beside it)."""
    _, a, _, _ = instrument_number(title)
    _, b, _, _ = instrument_number(file_name(url))
    return bool(
        a and b and a.split()[0] == b.split()[0] and a != b
    )  # a Cap. and an Act No. may both be right


def page_links(soup, page_url: str) -> dict[str, dict]:
    """Every document a page links or embeds, by address: its link texts and the elements naming it
    (an embedded viewer's file= address included)."""
    links: dict[str, dict] = {}
    for el in soup.find_all(["a", "iframe", "embed", "object"]):
        href = el.get("href") or el.get("src") or el.get("data") or ""
        if not href or href.startswith(("#", "mailto:", "javascript:")):
            continue
        url = address(page_url, href)
        inner = parse_qs(urlsplit(url).query).get("file")
        if inner and DOCUMENT.search(urlsplit(inner[0]).path):  # a PDF viewer's file= address
            url = address(page_url, inner[0])
        if not DOCUMENT.search(urlsplit(url).path):
            continue
        entry = links.setdefault(url, {"texts": [], "elements": []})
        entry["texts"] += [el.get_text(" "), el.get("title") or ""]
        entry["elements"].append(el)
    return links


def link_items(
    found, client, soup, page_url: str, page_name: str, source_id: str, default: str | None
) -> int:
    """A page's linked documents as items: kind and number from the title (or the file's name), the
    page's own kind when the title names none; reports, forms, drafts and files off the source's hosts
    rejected with the reason."""
    hosts = set(SOURCES[source_id]["file_hosts"])
    kept = 0
    for url, entry in page_links(soup, page_url).items():
        title, title_from, link_text = _best_title(entry["texts"], url)
        what = {"url": url, "title": title, "page": page_name}
        why = on_path(url, hosts, r".") or sane_title(title)
        if why:
            found.reject(why, **what)
            continue
        if _conflict(title, url):  # the link's words name another instrument than its file
            link_text, title, title_from = (
                title,
                _plain(file_name(url)),
                "file name (the link's words differ)",
            )
        kind, number, mentioned, not_law = regulator_kind(title, file_name(url), default)
        if not_law:
            found.reject(not_law, **what)
            continue
        found.add(
            url,
            kind,
            {
                "title": title,
                "title_from": title_from,
                "link_text": link_text,
                "number": number,
                "cap": cap_of(title),
                "mentions": mentioned,
                "year": title_year(title) or title_year(file_name(url)),
                "file_name": file_name(url),
                "page": page_name,
            },
            raw=fragment(entry["elements"][0].parent),
            listing_url=page_url,
            refused=refusal(client, url),
        )
        kept += 1
    return kept


def read_pages(source_id: str):
    """A reader for a source whose listing is a few pages of linked files (its "pages", each with the
    kind its entries have when their titles name none)."""

    def reader(client, found, state: dict, log=print, budget=None) -> None:
        cursor = {}
        for name, url in SOURCES[source_id]["pages"].items():
            soup = _soup(get(client, url))
            kept = link_items(found, client, soup, url, name, source_id, PAGE_DEFAULTS.get((source_id, name)))
            cursor[name] = kept
            log(f"{source_id}: {name}: {kept} documents")
            if not kept:
                found.notes.append(f"{name} ({url}) lists no document")
        if not found.items:
            raise SourceStopped(f"{source_id}: no page lists a document: the pages changed")
        found.cursor = {"pages": cursor, "items": len(found.items)}

    reader.__name__ = f"read_{source_id}"
    return reader


PAGE_DEFAULTS = {
    ("nema", "laws"): "act",
    ("nema", "regulations"): "regulation",
    ("ppda", "legal framework"): None,
    ("ppda", "regulations"): "regulation",
    ("ursb", "business registration"): "regulation",
    ("ursb", "intellectual property"): None,
    ("ursb", "copyright"): None,
    ("ucc", "standards and frameworks"): "guideline",
    ("ucc", "regulations 2019"): "regulation",
}


# --- Parliament of Uganda: the Acts year pages ------------------------------------------------------

PARLIAMENT = "https://www.parliament.go.ug"
YEAR_PAGE = re.compile(r"^/acts/acts-((?:19|20)\d\d)/?$")
CMIS = re.compile(r"^/cmis/views/[0-9a-f-]{36}%253B\d+\.\d+$", re.I)
PRINTED_SIZE = re.compile(r"\(\s*(?:PDF|DOCX?|MS ?WORD)\s*,\s*([\d.,]+\s*[KMG]?B)\s*\)", re.I)


def read_parliament_acts(client, found, state: dict, log=print, budget=None) -> None:
    years: dict[int, str] = {}
    for index in (f"{PARLIAMENT}/acts", f"{PARLIAMENT}/acts?page=1"):
        soup = _soup(get(client, index))
        for link in soup.find_all("a", href=True):
            url = address(index, link["href"])
            m = YEAR_PAGE.match(urlsplit(url).path)
            if m and urlsplit(url).hostname in ("www.parliament.go.ug", "parliament.go.ug"):
                years.setdefault(int(m.group(1)), url)
    if not years:
        raise SourceStopped("the Acts index lists no year pages: the page changed")
    cursor = {}
    for year, url in sorted(years.items()):
        soup = _soup(get(client, url))
        before = len(found.items) + len(found.rejected)
        for link in soup.find_all("a", href=True):
            file_url = address(url, link["href"])
            if urlsplit(file_url).hostname != "cmis.parliament.go.ug":
                continue
            parliament_act(found, client, link, file_url, year, url)
        cursor[year] = len(found.items) + len(found.rejected) - before
        if not cursor[year]:
            found.notes.append(f"Acts {year} ({url}) lists no file")
    found.cursor = {"years": cursor, "items": len(found.items)}


def parliament_act(found, client, link, url: str, year: int, page_url: str) -> None:
    text = clean(link.get_text(" "))
    row = link.find_parent(["tr", "li", "div"]) or link.parent
    around = clean(row.get_text(" ")) if row is not None else text
    size = PRINTED_SIZE.search(around)
    name = PRINTED_SIZE.sub("", text).strip()
    title = _plain(name) if re.search(r"\.(pdf|docx?)$", name, re.I) else name
    title = re.sub(r"\s*\((?:Working Copy|\d)\)\s*$", "", title, flags=re.I).strip() or title
    what = {"url": url, "title": title, "year_page": year}
    why = on_path(url, {"cmis.parliament.go.ug"}, CMIS.pattern) or sane_title(title)
    if why:
        found.reject(why, **what)
        return
    kind = words_kind(title)
    if kind not in ("act", "constitutional_amendment"):
        found.reject(f"not an Act by its name ({kind or 'no kind named'})", **what)
        return
    marked, number, _, _ = instrument_number(title)
    found.add(
        url,
        kind,
        {
            "title": title,
            "file_name": name,
            "number": number if marked == "act" else None,
            "year": title_year(title) or year,
            "year_page": year,
            "size_as_listed": size.group(1) if size else None,
            "version": "as enacted",
        },
        raw=fragment(row),
        listing_url=page_url,
        refused=refusal(client, url),
    )


# --- Parliament of Uganda: the Bill Tracker --------------------------------------------------------

TRACKER = "https://bills.parliament.ug/"
ASSENTED = re.compile(r"\bassent(?:ed)?\b", re.I)
NOT_AN_ACT_FILE = re.compile(
    r"\bbills?\b|\breport\b|\bcertificate\b|\bminority\b|\bfinancial implications?\b|\bmemorandum\b", re.I
)


def _columns(table) -> list[str]:
    head = table.find("thead") or table
    row = head.find("tr")
    return [clean(c.get_text(" ")).lower() for c in row.find_all(["th", "td"])] if row is not None else []


def read_bill_tracker(client, found, state: dict, log=print, budget=None) -> None:
    soup = _soup(get(client, TRACKER))
    table = next((t for t in soup.find_all("table") if {"title", "status"} <= set(_columns(t))), None)
    if table is None:
        raise SourceStopped(f"no table of bills at {TRACKER}: the page changed")
    columns = _columns(table)
    rows = [tr for tr in table.find_all("tr") if tr.find("td")]
    if not rows:
        raise SourceStopped("the table of bills has no rows")
    since = SOURCES["bill-tracker"]["from_year"]
    opened, left = 0, {"not assented": 0, "tabled before": 0}
    for tr in rows:
        cells = [clean(td.get_text(" ")) for td in tr.find_all("td")]
        row = dict(zip(columns, cells, strict=False))
        status = row.get("status", "")
        tabled = to_date(row.get("date tabled"))
        number = row.get("bill no") or row.get("bill no.") or row.get("bill number")
        year = int(tabled[:4]) if tabled else year_in(number or "") or title_year(row.get("title", ""))
        if not ASSENTED.search(status) or re.search(r"\bawaiting\b|\bwaiting\b", status, re.I):
            left["not assented"] += 1
            continue
        if not year or year < since:
            left["tabled before"] += 1
            continue
        link = next(
            (a for a in tr.find_all("a", href=True) if "user_bill_stage.php" in a["href"]),
            None,
        )
        bill = {
            "bill_number": number,
            "bill_title": row.get("title"),
            "bill_type": row.get("bill type"),
            "tabled_on": tabled,
            "committee": row.get("committee"),
            "status": status,
            "sponsor": row.get("sponsor"),
        }
        if link is None:
            found.no_file("act", bill, "the bill's row opens no record", listing_url=TRACKER)
            continue
        record_url = address(TRACKER, link["href"])
        why = on_path(record_url, {"bills.parliament.ug"}, r"^/user_bill_stage\.php\?billid=\d+$")
        if why:
            found.reject(why, url=record_url, title=row.get("title"))
            continue
        bill_record(found, client, _soup(get(client, record_url)), bill, record_url)
        opened += 1
    found.cursor = {"bills": len(rows), "opened": opened, "left_out": left, "items": len(found.items)}
    found.notes.append(
        f"{len(rows)} bills listed; {opened} assented bills tabled from {since} opened; "
        f"{left['not assented']} not assented, {left['tabled before']} tabled before {since} (their Acts "
        "are on Parliament's year pages)"
    )


def _labelled(soup, label: str) -> str | None:
    """The text beside a label on a record page ('Object of the Bill: ...')."""
    node = soup.find(string=re.compile(rf"^\s*{label}\s*:?\s*$", re.I))
    if node is None:
        return None
    holder = node.find_parent(["th", "td", "dt", "label", "strong", "b", "h4", "h5", "p", "div", "span"])
    nxt = holder.find_next_sibling() if holder is not None else None
    if nxt is None and holder is not None and holder.parent is not None:
        nxt = holder.parent.find_next_sibling()
    return clean(nxt.get_text(" ")) if nxt is not None else None


def bill_record(found, client, soup, bill: dict, record_url: str) -> None:
    """A bill's record page: the attached file that is the Act (not the bill, a report or a
    certificate) is the item, with the bill's details; a record without one is recorded so."""
    stages = []  # the page's timeline: a box per stage reached, its date beside its heading
    for box in soup.select("div[id].row"):
        heading, when = box.find(["h3", "h4"]), box.select_one(".timeline-icon")
        date = to_date(clean(when.get_text(" "))) if when is not None else None
        if heading is not None and date:
            stages.append({"date": date, "stage": clean(heading.get_text(" "))})
    listed = {
        **bill,
        "object": _labelled(soup, "Object of the Bill"),
        "stages": stages,
        "record_page": record_url,
    }
    acts = []
    for url, entry in page_links(soup, record_url).items():
        title, _, link_text = _best_title(entry["texts"], url)
        named = _plain(file_name(url))
        if on_path(url, {"bills.parliament.ug"}, r"^/(?:attachments|uploads)/"):
            continue
        if words_kind(named) in ("act", "constitutional_amendment") and not NOT_AN_ACT_FILE.search(named):
            acts.append((url, title, link_text, named, entry))
        elif words_kind(title) in ("act", "constitutional_amendment") and not NOT_AN_ACT_FILE.search(title):
            acts.append((url, title, link_text, named, entry))
    if not acts:
        found.no_file("act", listed, "the record attaches no Act file", record_url=record_url)
        return
    for url, title, link_text, named, entry in acts:
        act_title = named if words_kind(named) in ("act", "constitutional_amendment") else title
        kind = words_kind(act_title)
        marked, number, _, _ = instrument_number(act_title)
        found.add(
            url,
            kind,
            {
                "title": act_title,
                "title_from": "file name" if act_title == named else "link text",
                "link_text": link_text if link_text != act_title else None,
                "number": number if marked == "act" else None,
                "year": title_year(act_title),
                "file_name": file_name(url),
                "version": "as assented",
                **listed,
            },
            raw=fragment(entry["elements"][0].parent),
            listing_url=TRACKER,
            record_url=record_url,
            refused=refusal(client, url),
        )


# --- Uganda Law Reform Commission: the portal's data interface (Strapi) ------------------------------

ULRC_API = "https://laws.go.ug/api"
CONSTITUTIONS = f"{ULRC_API}/constitutions?populate=*&sort=id:asc&pagination[limit]=100"
REVISED = f"{ULRC_API}/laws-of-ugandas?sort=id:asc&pagination[page]={{page}}&pagination[pageSize]=100"
SUBSCRIPTION = "behind a subscription"
AMENDING = re.compile(r"Act\s+(\d{1,3})\s+of\s+((?:19|20)\d\d)")
TRANSLATION = (
    "a translation the listing does not mark as an official text: waits for the owner's decision on the "
    "translations (survey decision 10)"
)


def _attributes(entry: dict) -> dict:
    return entry.get("attributes") or entry


def read_ulrc_constitution(client, found, state: dict, log=print, budget=None) -> None:
    answer = _json(get(client, CONSTITUTIONS))
    entries = answer.get("data") or []
    total = int(((answer.get("meta") or {}).get("pagination") or {}).get("total") or len(entries))
    if not entries:
        raise SourceStopped(f"no Constitution entries at {CONSTITUTIONS}")
    if total != len(entries):
        found.complete = False
        found.notes.append(f"the interface counts {total} Constitution entries; {len(entries)} were read")
    files: dict[str, list[dict]] = {}  # every listing of each file, flat and nested
    for entry in entries:
        a = _attributes(entry)
        if a.get("constFileURL"):
            files.setdefault(a["constFileURL"], []).append(
                {
                    "entry": entry.get("id"),
                    "language_group": a.get("constitutionType"),
                    "name": clean(a.get("constName")),
                    "description": a.get("constDescription"),
                    "date": a.get("commencement"),
                    "access": a.get("accessType"),
                }
            )
        for pub in (a.get("publications") or {}).get("data") or []:
            p = _attributes(pub)
            if p.get("publicationFileURL"):
                files.setdefault(p["publicationFileURL"], []).append(
                    {
                        "entry": entry.get("id"),
                        "publication": pub.get("id"),
                        "language_group": a.get("constitutionType"),
                        "name": clean(p.get("publicationName")),
                        "description": p.get("publicationDescription"),
                        "date": p.get("entryDate"),
                        "access": p.get("publlicationAccess") or p.get("publicationAccess"),
                    }
                )
    for url, listings in files.items():
        constitution_file(found, client, https(url), listings)
    found.cursor = {"entries": len(entries), "files": len(files), "items": len(found.items)}


def constitution_file(found, client, url: str, listings: list[dict]) -> None:
    english = any((x["language_group"] or "").lower() == "english" for x in listings)
    access = sorted({x["access"] for x in listings if x.get("access")})
    named = next((x["name"] for x in listings if x.get("name")), None) or _plain(file_name(url))
    description = next((x["description"] for x in listings if x.get("description")), None)
    listed = {
        "title": "Constitution of the Republic of Uganda, 1995" if english else named,
        "title_from": "the portal's description ('updated Constitution of the Republic of Uganda, 1995')"
        if english
        else "listing name",
        "listed_names": sorted({x["name"] for x in listings if x.get("name")}),
        "year": 1995,
        "language": "en" if english else named,
        "date_as_listed": next((x["date"] for x in listings if x.get("date")), None),
        "description": clean(description) if english else None,
        "amended_by": [f"Act {n} of {y}" for n, y in AMENDING.findall(description or "")]
        if english
        else None,
        "version": "updated (ULRC's note lists the amending Acts it includes)" if english else "translation",
        "access": access,
        "access_note": "listed both as Free and as For Subscription; the Free listing is followed"
        if {"Free", "For Subscription"} <= set(access)
        else None,
        "entries": [{k: x.get(k) for k in ("entry", "publication") if x.get(k)} for x in listings],
        "file_name": file_name(url),
    }
    what = {"url": url, "title": listed["title"]}
    why = on_path(url, set(SOURCES["ulrc-constitution"]["file_hosts"]), r"\.pdf$")
    if why:
        found.reject(why, **what)
        return
    if not english:
        found.no_file("constitution", {**listed, "file_url": url}, TRANSLATION)
        return
    if "Free" not in access:
        found.no_file("constitution", listed, SUBSCRIPTION)
        return
    found.add(
        url, "constitution", listed, raw=listings, listing_url=CONSTITUTIONS, refused=refusal(client, url)
    )


FRONT_MATTER = re.compile(r"\btopical titles\b|\bindex\b|\bchronological table\b|\bpreface\b", re.I)


def read_ulrc_revised(client, found, state: dict, log=print, budget=None) -> None:
    """The 7th Revised Edition's metadata, page by page. Every Act is behind a subscription: recorded
    without a file, its file address neither kept nor requested."""
    page, pages, total, seen = 1, 1, 0, set()
    while page <= pages:
        url = REVISED.format(page=page)
        answer = _json(get(client, url))
        info = (answer.get("meta") or {}).get("pagination") or {}
        pages, total = int(info.get("pageCount") or 0), int(info.get("total") or 0)
        for entry in answer.get("data") or []:
            seen.add(entry.get("id"))
            revised_act(found, entry, url)
        page += 1
    if not seen:
        raise SourceStopped(f"no revised Acts at {REVISED.format(page=1)}")
    if len(seen) != total:
        found.complete = False
        found.notes.append(f"the interface counts {total} entries; {len(seen)} were read")
    found.notes.append(
        "metadata only: every revised Act is behind a subscription; no file address is kept or requested"
    )
    found.cursor = {"entries": total, "read": len(seen), "items": len(found.items)}


def revised_act(found, entry: dict, listing_url: str) -> None:
    a = _attributes(entry)
    name = clean(a.get("actName"))
    cap = clean(a.get("cap"))
    cap = cap.upper() if re.fullmatch(r"\d{1,3}[A-Za-z]?", cap) else None
    law_type = clean(a.get("lawType"))
    listed = {
        "title": name,
        "number": f"Cap. {cap}" if cap else None,
        "cap": cap,
        "year": title_year(name),
        "long_title": clean(a.get("actDescription")) or None,
        "thematic_title": clean(a.get("actTitle")) or None,
        "thematic_title_number": clean(a.get("actTitleNumber")) or None,
        "commencement": to_date(a.get("Commencement")),
        "law_type": law_type,
        "access": clean(a.get("accessType")) or None,
        "version": "7th Revised Edition (consolidated to 31 December 2023)",
        "record_id": entry.get("id"),
        "updated": a.get("updatedAt"),
    }
    what = {"title": name, "record_id": entry.get("id")}
    why = sane_title(name)
    if why:
        found.reject(why, **what)
        return
    if FRONT_MATTER.search(name):
        found.reject("front matter of the revised edition, not a law", **what)
        return
    if law_type.lower() == "consolidated":
        kind = "compilation"
    elif re.search(r"\bconstitution\b", name, re.I) and not re.search(r"\bact\b", name, re.I):
        kind = "constitution"
    else:
        kind = "act"
    found.no_file(kind, listed, SUBSCRIPTION, listing_url=listing_url)


# --- Judiciary of Uganda: publications ---------------------------------------------------------------

JUDICIARY = "https://www.judiciary.go.ug"
JUDICIARY_INDEX = f"{JUDICIARY}/data/publications/"
CATEGORY = re.compile(r"^/data/dpublications/(\d+)/")
JUDICIARY_FILES = r"^/files/(?:downloads|publications)/"
JUDICIARY_DEFAULTS = {"rules": "rules", "circulars": "circular"}
MOST_PAGES = 40  # of one category (10 a page)


def read_judiciary(client, found, state: dict, log=print, budget=None) -> None:
    soup = _soup(get(client, JUDICIARY_INDEX))
    wanted = SOURCES["judiciary"]["categories"]
    categories: dict[str, str] = {}
    for link in soup.find_all("a", href=True):
        text = clean(link.get_text(" "))
        url = address(JUDICIARY_INDEX, link["href"])
        if not CATEGORY.match(urlsplit(url).path):
            continue
        for key, label in wanted.items():
            if text.lower().startswith(label.lower()) and key not in categories:
                categories[key] = url
    missing = [wanted[k] for k in wanted if k not in categories]
    if missing:
        raise SourceStopped(f"the publications index has no category {missing}: the page changed")
    cursor = {}
    for key, first in categories.items():
        number = CATEGORY.match(urlsplit(first).path).group(1)
        queue, seen, kept = [first], set(), 0
        while queue and len(seen) < MOST_PAGES:
            url = queue.pop(0)
            if url in seen:
                continue
            seen.add(url)
            page = _soup(get(client, url))
            kept += link_items(found, client, page, url, wanted[key], "judiciary", JUDICIARY_DEFAULTS[key])
            for link in page.find_all("a", href=True):
                nxt = address(url, link["href"])
                path = urlsplit(nxt).path
                if path.startswith(f"/data/dpublications/{number}/") and "page" in path and nxt not in seen:
                    queue.append(nxt)
        if queue:
            found.complete = False
            found.notes.append(f"{wanted[key]}: stopped after {MOST_PAGES} pages")
        cursor[key] = {"pages": len(seen), "documents": kept}
    found.cursor = {"categories": cursor, "items": len(found.items)}


# --- Bank of Uganda: the supervision record of its data interface (Strapi) --------------------------

BOU = "https://bou.or.ug"
BOU_FEED = (
    f"{BOU}/api/supervision?populate=actsAndRegulations.overview&populate=actsAndRegulations.category.items.file"
    "&populate=supervisoryCirculars.overview&populate=supervisoryCirculars.year.items.file"
)
BOU_DEFAULTS = {"acts": "act", "regulations": "regulation"}


def read_bou(client, found, state: dict, log=print, budget=None) -> None:
    data = (_json(get(client, BOU_FEED)) or {}).get("data") or {}
    categories = (data.get("actsAndRegulations") or {}).get("category") or []
    years = (data.get("supervisoryCirculars") or {}).get("year") or []
    if not categories and not years:
        raise SourceStopped(f"the supervision record lists nothing at {BOU_FEED}: the feed changed")
    counts = {}
    for category in categories:
        name = clean(category.get("category"))
        default = BOU_DEFAULTS.get(name.lower())
        if default is None:
            found.notes.append(f"category {name!r} not read: unknown")
            continue
        for entry in category.get("items") or []:
            bou_item(found, client, entry, default, {"category": name})
        counts[name] = len(category.get("items") or [])
    for year in years:
        for entry in year.get("items") or []:
            bou_item(
                found,
                client,
                entry,
                "circular",
                {"category": "Supervisory Circulars", "year": year.get("year")},
            )
        counts[f"circulars {year.get('year')}"] = len(year.get("items") or [])
    found.cursor = {"listed": counts, "items": len(found.items)}


def bou_item(found, client, entry: dict, default: str, where: dict) -> None:
    title = clean(entry.get("title"))
    file = entry.get("file") or {}
    name = file.get("name") or ""
    what = {"title": title, "file": name, **where}
    if not file.get("url"):
        found.no_file(default, {"title": title, **where}, "the entry has no file", listing_url=BOU_FEED)
        return
    url = address(BOU, file["url"])
    why = on_path(url, {"bou.or.ug"}, r"^/uploads/") or sane_title(title or name)
    why = why or (
        None
        if DOCUMENT.search(urlsplit(url).path)
        else f"a {file.get('ext') or 'non-PDF'} file, not a document"
    )
    if why:
        found.reject(why, url=url, **what)
        return
    # a circular's file name may name the law it is about ('..._Regulations_2015.pdf'): only its title counts
    named = default != "circular" and not (words_kind(title) or instrument_number(title)[1])
    words = (_plain(name) or title) if named else title
    kind, number, mentioned, not_law = regulator_kind(words, name if default != "circular" else None, default)
    if not_law:
        found.reject(not_law, url=url, **what)
        return
    size = file.get("size")  # in KB, as Strapi gives it
    found.add(
        url,
        kind,
        {
            "title": title,
            "description": clean(entry.get("description"))
            if clean(entry.get("description")) != title
            else None,
            "number": number,
            "cap": cap_of(title) or cap_of(name),
            "mentions": mentioned,
            "year": title_year(title)
            or title_year(name)
            or year_in(str(entry.get("year") or where.get("year") or "")),
            "month": entry.get("month"),
            "file_name": name,
            "size_kb": size,
            "size_bytes": int(round(size * 1024)) if isinstance(size, int | float) else None,
            "uploaded": (file.get("createdAt") or "")[:10] or None,
            "file_hash": file.get("hash"),
            "file_host_note": "the feed gives the file's path only; its host is taken to be the feed's own",
            **where,
        },
        raw=entry,
        listing_url=BOU_FEED,
        refused=refusal(client, url),
    )


# --- Capital Markets Authority: the Regulations page and the media feed ------------------------------

CMA = "https://cmauganda.co.ug"
CMA_PAGE = f"{CMA}/regulations/"
CMA_MEDIA_FIELDS = "id,date,modified,slug,title,source_url,mime_type,media_details,post"
CMA_DOWNLOAD = r"^/wp-content/plugins/download-attachments/includes/download\.php\?id=[A-Za-z0-9_,-]+$"
CMA_HOSTS = {"cmauganda.co.ug", "www.cmauganda.co.ug"}


def read_cma(client, found, state: dict, log=print, budget=None) -> None:
    media, page, pages, total = [], 1, 1, 0
    while page <= pages:
        url = f"{CMA}/wp-json/wp/v2/media?mime_type=application/pdf&per_page=100&page={page}&_fields={CMA_MEDIA_FIELDS}"
        answer = _ok(get(client, url))
        pages = int(answer.headers.get("x-wp-totalpages") or 1)
        total = int(answer.headers.get("x-wp-total") or 0)
        media += [(entry, url) for entry in _json(answer)]
        page += 1
    if total and len(media) != total:
        found.notes.append(f"the media feed counts {total} PDFs and serves {len(media)} over {pages} page(s)")
    by_title: dict[str, list] = {}
    for entry, url in media:
        by_title.setdefault(_title_key(clean((entry.get("title") or {}).get("rendered"))), []).append(
            (entry, url)
        )
    soup = _soup(get(client, CMA_PAGE))
    rows = soup.select("table.da-attachments-table tr") or [
        a.find_parent("tr") for a in soup.select("a.attachment-link")
    ]
    rows = [r for r in rows if r is not None and r.select_one("a.attachment-link")]
    if not rows:
        raise SourceStopped(f"the Regulations page lists no downloads at {CMA_PAGE}: the page changed")
    used = set()
    for tr in rows:
        link = tr.select_one("a.attachment-link")
        title = clean(link.get("title") or link.get_text(" "))
        url = address(CMA_PAGE, link["href"])
        size = tr.select_one(".attachment-size")
        same = by_title.get(_title_key(title)) or []
        used |= {e.get("id") for e, _ in same}
        why = on_path(url, CMA_HOSTS, CMA_DOWNLOAD) or sane_title(title)
        kind, number, mentioned, not_law = regulator_kind(title, None, "regulation")
        if why or not_law:
            found.reject(why or not_law, url=url, title=title, page="regulations")
            continue
        found.add(
            url,
            kind,
            {
                "title": title,
                "number": number,
                "mentions": mentioned,
                "year": title_year(title),
                "size_as_listed": clean(size.get_text(" ")) if size is not None else None,
                "size_bytes": next(((e.get("media_details") or {}).get("filesize") for e, _ in same), None),
                "media_ids": [e.get("id") for e, _ in same] or None,
                "page": "regulations",
            },
            raw=fragment(tr),
            listing_url=CMA_PAGE,
            alternates=[https(e.get("source_url") or "") for e, _ in same if e.get("source_url")],
            refused=refusal(client, url),
        )
    for entry, url in media:
        if entry.get("id") not in used:
            cma_media(found, client, entry, url)
    found.cursor = {"page_rows": len(rows), "media": len(media), "items": len(found.items)}


def cma_media(found, client, entry: dict, listing_url: str) -> None:
    """A PDF in the media feed, kept only when its title names a kind of law (the feed is mostly job
    adverts, reports, enforcement decisions and procurement notices)."""
    title = clean((entry.get("title") or {}).get("rendered"))
    url = https(entry.get("source_url") or "")
    name = file_name(url)
    what = {"url": url, "title": title, "feed": "media"}
    why = on_path(url, CMA_HOSTS, r"^/wp-content/uploads/") or sane_title(title or name)
    why = why or (None if DOCUMENT.search(urlsplit(url).path) else "not a PDF or Word file")
    if why:
        found.reject(why, **what)
        return
    kind, number, mentioned, not_law = regulator_kind(title, name, None)
    if not_law:
        found.reject(not_law, **what)
        return
    size = (entry.get("media_details") or {}).get("filesize")
    found.add(
        url,
        kind,
        {
            "title": title,
            "number": number,
            "mentions": mentioned,
            "year": title_year(title) or title_year(name),
            "uploaded": (entry.get("date") or "")[:10] or None,
            "media_id": entry.get("id"),
            "size_bytes": size,
            "file_name": name,
        },
        raw=entry,
        listing_url=listing_url,
        refused=refusal(client, url),
    )


# --- Personal Data Protection Office: the knowledge centre's data interface -------------------------

PDPO_API = "https://api.pdpo.go.ug"
PDPO_CATEGORIES = f"{PDPO_API}/information_center/categories"
PDPO_FEED = f"{PDPO_API}/information_center/resources/public?page={{page}}&limit=100"
PDPO_STORAGE = "https://docfy.pdpo.labs.govnet.ug/api/storage/"
PDPO_KEPT = {"regulatory information": None, "circulars & public notices": "circular"}
PDPO_WRAPPED = (
    "the site serves its files only base64-encoded inside a JSON answer (docfy.pdpo.labs.govnet.ug/api/"
    "storage/{filename}): the fetch job unwraps it (listed as wrapped: base64-json) and stores the PDF"
)


def read_pdpo(client, found, state: dict, log=print, budget=None) -> None:
    categories = {
        c.get("id"): clean(c.get("name"))
        for c in (_json(get(client, PDPO_CATEGORIES)) or {}).get("data") or []
    }
    if not categories:
        raise SourceStopped(f"no knowledge-centre categories at {PDPO_CATEGORIES}")
    rows, page, pages, total = [], 1, 1, 0
    while page <= pages:
        url = PDPO_FEED.format(page=page)
        data = (_json(get(client, url)) or {}).get("data") or {}
        pages, total = int(data.get("totalPages") or 0), int(data.get("totalRows") or 0)
        rows += [(row, url) for row in data.get("rows") or []]
        page += 1
    if len(rows) != total:
        found.complete = False
        found.notes.append(f"the interface counts {total} resources; {len(rows)} were read")
    for row, url in rows:
        pdpo_resource(found, client, row, categories.get(row.get("categoryId")) or "", url)
    found.notes.append(PDPO_WRAPPED)
    found.cursor = {"resources": total, "categories": categories, "items": len(found.items)}


def pdpo_resource(found, client, row: dict, category: str, listing_url: str) -> None:
    title = clean(row.get("title"))
    what = {"title": title, "category": category, "resource_id": row.get("id")}
    if category.lower() not in PDPO_KEPT:
        reason = (
            "a decision on a complaint: names individuals; waits for a privacy policy (survey decision 7)"
            if "decision" in category.lower()
            else f"a {category or 'resource'} entry, not a law"
        )
        found.reject(reason, **what)
        return
    if (row.get("type") or "").upper() != "PDF" or not row.get("filename"):
        found.reject(f"not a PDF ({row.get('type')})", **what)
        return
    kind, number, mentioned, not_law = regulator_kind(title, None, PDPO_KEPT[category.lower()])
    why = sane_title(title) or not_law
    if why:
        found.reject(why, **what)
        return
    # Before 2026-12-08 these were noted without a file, as the fetch took files only; the fetch job now
    # unwraps them (owner, 2026-12-08: the Data Protection and Privacy Regulations 2021 were never stored).
    url = PDPO_STORAGE + quote(row["filename"])
    found.add(
        url,
        kind,
        {
            "title": title,
            "number": number,
            "mentions": mentioned,
            "year": title_year(title),
            "category": category,
            "description": clean(row.get("description")) or None,
            "created": row.get("createdAt"),
            "resource_id": row.get("id"),
            "file_name": row.get("filename"),
            "wrapped": "base64-json",
        },
        raw=row,
        listing_url=listing_url,
        refused=refusal(client, url),
    )


# --- wave 3, banking and fintech: IRA, URBRA (Download Manager), UMRA (media feed), DPF (single files) ----

WPDM_FIELDS = "id,date,modified,slug,link,title,wpdmcategory"
EXTRA_NOT_LAW = re.compile(
    r"\bstatement of the\b|\bjournal\b|\btimes issue\b|\bquestion+aire\b|\bguide ?book\b|\bsupport for website\b",
    re.I,
)
# what even a category kept whole leaves out: forms, checklists, reports, calculation tools, surveys
KEEP_ALL_NOT_LAW = re.compile(
    r"\bforms?\b|\bchecklist\b|\breports?\b|\btool\b|\bsurvey\b|\bstatutory return dates\b", re.I
)

COMPLYING = re.compile(r"^(?:circular\W*)?(?:compliance with|timelines for compliance)\b", re.I)


def _only_advert(plain: str) -> bool:
    """Whether the only words that make a title a publication are about adverts ("Advertisement Guideline")."""
    hits = [m.group(0).lower() for m in NOT_LAW.finditer(plain)]
    return bool(hits) and all(h.startswith("advert") for h in hits)


WPDM_DOWNLOAD = r"^/download/[^/?]+/\?wpdmdl=\d+$"


def read_wpdm(source_id: str):
    """A reader for a WordPress Download Manager site through its data interface: the categories' ids by
    slug, then each chosen category's packages (100 a request, every page read); a package's download
    address is its page with ?wpdmdl=<id>. A package in two categories is one item."""

    def reader(client, found, state: dict, log=print, budget=None) -> None:
        source = SOURCES[source_id]
        base = "https://" + urlsplit(source["url"]).hostname
        hosts = set(source["file_hosts"])
        categories_url = f"{base}/wp-json/wp/v2/wpdmcategory?per_page=100&_fields=id,name,slug,count"
        categories = {c.get("slug"): c for c in _json(get(client, categories_url)) or []}
        cursor = {}
        for slug, default in source["categories"].items():
            category = categories.get(slug)
            if category is None:
                raise SourceStopped(
                    f"{source_id}: no category {slug!r} at {categories_url}: the site changed"
                )
            packages, page, pages, total = [], 1, 1, 0
            while page <= pages:
                url = (
                    f"{base}/wp-json/wp/v2/wpdmpro?wpdmcategory={category['id']}&per_page=100&page={page}"
                    f"&_fields={WPDM_FIELDS}"
                )
                answer = _ok(get(client, url))
                pages = int(answer.headers.get("x-wp-totalpages") or 1)
                total = int(answer.headers.get("x-wp-total") or 0)
                packages += [(entry, url) for entry in _json(answer)]
                page += 1
            if total and len(packages) != total:
                found.complete = False
                found.notes.append(f"{slug}: the feed counts {total} packages; {len(packages)} were read")
            kept = sum(
                1
                for entry, url in packages
                if wpdm_package(found, client, entry, url, category, default, source, hosts)
            )
            cursor[slug] = {"packages": len(packages), "kept": kept, "category_id": category["id"]}
            log(f"{source_id}: {slug}: {len(packages)} packages, {kept} kept")
        if not found.items:
            raise SourceStopped(f"{source_id}: no category lists a package: the site changed")
        found.cursor = {"categories": cursor, "items": len(found.items)}

    reader.__name__ = f"read_{source_id}"
    return reader


def wpdm_package(found, client, entry: dict, listing_url: str, category: dict, default: str, source, hosts):
    title = clean((entry.get("title") or {}).get("rendered"))
    record_url = https(entry.get("link") or "")
    what = {"title": title, "category": category.get("name"), "package_id": entry.get("id")}
    if not record_url or not entry.get("id"):
        found.reject("the package names no page or id", **what)
        return None
    url = f"{record_url.rstrip('/')}/?wpdmdl={entry['id']}"
    plain = _plain(title)
    why = on_path(url, hosts, WPDM_DOWNLOAD) or sane_title(title)
    why = why or (
        "a statement, journal, guidebook or questionnaire, not a law" if EXTRA_NOT_LAW.search(plain) else None
    )
    kind, number, mentioned, not_law = regulator_kind(title, None, None)
    kind_from = None
    keep_all = category.get("slug") in source.get("keep_all", ())
    if keep_all and KEEP_ALL_NOT_LAW.search(plain):  # forms, reports and tools, even in a category kept whole
        not_law = "a report, form, list, advert or other publication, not a law"
    elif (
        not_law == "the title names no kind of law"
    ):  # the category's own kind ("REG 2020" under regulations)
        kind, not_law = default, None
        kind_from = f"the category ({category.get('name')}); the title names no kind"
    elif not_law and _only_advert(plain) and words_kind(plain) in ("guideline", "directive", "circular"):
        not_law = None  # "The Insurance Advertisement Guideline, 2016": guidance on adverts, not an advert
        kind = words_kind(plain)
    elif not_law and keep_all:  # a category kept whole for the owner's scope question
        kind, not_law, kind_from = default, None, f"the category ({category.get('name')}), kept whole"
    if keep_all and not not_law and kind in MADE_LAW and COMPLYING.match(plain):
        # "COMPLIANCE WITH ANTI-MONEY LAUNDERING ACT 2013": a circular on a law, not the law
        kind, number, mentioned = default, None, mentioned or number
        kind_from = f"the category ({category.get('name')}): a circular on complying with a law"
    if why or not_law:
        found.reject(why or not_law, url=url, **what)
        return None
    return found.add(
        url,
        kind,
        {
            "title": title,
            "kind_from": kind_from,
            "number": number,
            "cap": cap_of(title),
            "mentions": mentioned,
            "year": title_year(title),
            "category": category.get("name"),
            "scope_question": (source.get("scope_questions") or {}).get(category.get("slug")),
            "posted": (entry.get("date") or "")[:10] or None,
            "modified": entry.get("modified"),
            "package_id": entry.get("id"),
            "package_page": record_url,
        },
        raw=entry,
        listing_url=listing_url,
        record_url=record_url,
        refused=refusal(client, url),
    )


UMRA = "https://umra.go.ug"
UMRA_MEDIA_FIELDS = "id,date,modified,slug,title,source_url,mime_type,media_details,post"
UMRA_HOSTS = {"umra.go.ug", "www.umra.go.ug"}
# a regulator's notice to its sector under another name ("CIRCULLAR TO DIGITAL LENDERS", "Advisory 0002")
UMRA_CIRCULAR = re.compile(r"\bcircul+ars?\b|\badvisory\b", re.I)
UMRA_NOT_LAW = EXTRA_NOT_LAW


def read_umra(client, found, state: dict, log=print, budget=None) -> None:
    media, page, pages, total = [], 1, 1, 0
    while page <= pages:
        url = f"{UMRA}/wp-json/wp/v2/media?mime_type=application/pdf&per_page=100&page={page}&_fields={UMRA_MEDIA_FIELDS}"
        answer = _ok(get(client, url))
        pages = int(answer.headers.get("x-wp-totalpages") or 1)
        total = int(answer.headers.get("x-wp-total") or 0)
        media += [(entry, url) for entry in _json(answer)]
        page += 1
    if total and len(media) != total:
        found.notes.append(f"the media feed counts {total} PDFs and serves {len(media)} over {pages} page(s)")
    if not media:
        raise SourceStopped(f"the media feed lists no PDFs at {UMRA}: the site changed")
    for entry, url in media:
        umra_media(found, client, entry, url)
    found.cursor = {"media": len(media), "items": len(found.items)}


def umra_media(found, client, entry: dict, listing_url: str) -> None:
    title = clean((entry.get("title") or {}).get("rendered"))
    url = https(entry.get("source_url") or "")
    name = file_name(url)
    what = {"url": url, "title": title, "feed": "media"}
    why = on_path(url, UMRA_HOSTS, r"^/wp-content/uploads/") or sane_title(title or name)
    why = why or (None if DOCUMENT.search(urlsplit(url).path) else "not a PDF or Word file")
    why = why or (
        "a statement, journal, guidebook or questionnaire, not a law"
        if UMRA_NOT_LAW.search(_plain(title))
        else None
    )
    if why:
        found.reject(why, **what)
        return
    kind, number, mentioned, not_law = regulator_kind(title, name, None)
    kind_from = None
    if not_law == "the title names no kind of law" and UMRA_CIRCULAR.search(_plain(title)):
        kind, not_law, kind_from = (
            "circular",
            None,
            "an advisory or circular to the sector (the title's word)",
        )
    if not_law:
        found.reject(not_law, **what)
        return
    size = (entry.get("media_details") or {}).get("filesize")
    found.add(
        url,
        kind,
        {
            "title": title,
            "kind_from": kind_from,
            "number": number,
            "mentions": mentioned,
            "year": title_year(title) or title_year(name),
            "uploaded": (entry.get("date") or "")[:10] or None,
            "media_id": entry.get("id"),
            "size_bytes": size,
            "file_name": name,
        },
        raw=entry,
        listing_url=listing_url,
        refused=refusal(client, url),
    )


def read_seeds(source_id: str):
    """A source of single files the survey found (no listing page read): only robots.txt is read, to know
    whether each may be fetched; the files themselves are never requested."""

    def reader(client, found, state: dict, log=print, budget=None) -> None:
        for seed in SOURCES[source_id]["seeds"]:
            found.add(
                seed["url"],
                seed["type"],
                seed["listed"],
                listing_url=None,
                refused=refusal(client, seed["url"]),
            )
        found.notes.append(
            "no listing page read: each file's address and size come from the survey of 2026-12-08"
        )

    reader.__name__ = f"read_{source_id}"
    return reader


# --- held sources --------------------------------------------------------------------------------


def held(source_id: str):
    def reader(client, found, state: dict, log=print, budget=None) -> None:
        raise SourceStopped(f"{source_id} is held: {SOURCES[source_id]['held']}")

    reader.__name__ = f"held_{source_id}"
    return reader


READERS = {
    "parliament-acts": read_parliament_acts,
    "bill-tracker": read_bill_tracker,
    "ulrc-constitution": read_ulrc_constitution,
    "ulrc-revised-edition": read_ulrc_revised,
    "judiciary": read_judiciary,
    "bou": read_bou,
    "cma": read_cma,
    "nema": read_pages("nema"),
    "ppda": read_pages("ppda"),
    "ursb": read_pages("ursb"),
    "ucc": read_pages("ucc"),
    "pdpo": read_pdpo,
    "uppc-gazette": held("uppc-gazette"),
    "era": held("era"),
    "ira": read_wpdm("ira"),
    "urbra": read_wpdm("urbra"),
    "umra": read_umra,
    "dpf": read_seeds("dpf"),
}
