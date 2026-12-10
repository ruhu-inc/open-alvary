"""How each Tanzanian source's listing is read (ingestion.countries.tz). A reader asks only for listing
pages, data feeds and robots.txt (and, for PDPC, each law's own page), never a document; it records
each listed document once, with what its listing says normalised ("listed") and the source's own record
("raw"), and logs what it leaves out and why. A file under a path robots.txt disallows is listed as
refused and never requested.

Titles are kept as listed, Kiswahili ones too (never translated); the language is recorded where the
listing gives it. Rows a hacked page injected (gambling links, SQL text echoed as search links) are
dropped unread: counted in the run's notes, never recorded. Zanzibar's own laws are listed without a
file (Zanzibar is noted only)."""

import calendar
import re
from datetime import date
from urllib.parse import parse_qs, urlsplit

from ingestion.catalogue_engine import (
    SourceStopped,
    _json,
    _soup,
    clean,
    file_name,
    fragment,
    https,
    on_path,
    sane_title,
    year_in,
)
from ingestion.countries.ug.readers import address, get, refusal
from ingestion.nigeria import SPAM

from .sources import OSG, SOURCES

# --- what a Tanzanian title says ------------------------------------------------------------------

_NL = r"(?<![A-Za-z])"
_YEAR = r"((?:19|20)\d\d)"
GN = re.compile(
    _NL + r"(?:GOVERNMENT\s+NOTICE|G\s*\.?\s*N|TANGAZO\s+LA\s+SERIKALI(?:\s*\(\s*G\s*\.?\s*N\s*\.?\s*\))?)"
    r"\s*[.,:]?\s*(?:N[OA0]\s*[.:]?\s*|NUMBER\s+)?(\d{1,4})([A-Z])?(?![\dA-Za-z])"
    r"(?:\s*(?:OF|LA|YA|/)\s*" + _YEAR + r")?",
    re.I,
)
ACT_NO = re.compile(
    _NL + r"(?:N[OA0]|NAM(?:BA)?)\s*\.?\s*(\d{1,3})(?!\d)\s*,?\s*(?:OF|YA|/)\s*(?:MWAKA\s+)?" + _YEAR, re.I
)
CAP = re.compile(_NL + r"(?:CAP(?:TER)?|CHAPTER|SURA(?:\s+YA)?)\s*\.?\s*(\d{1,3}[A-Z]?)(?![\dA-Za-z])", re.I)
ISSUE = re.compile(_NL + r"TOLEO\s*(?:LA|NA)?\s*\.?\s*(?:NA\s*\.?\s*)?(\d{1,3})(?!\d)", re.I)
VOLUME = re.compile(_NL + r"MWAKA\s+WA\s+(\d{1,3})(?!\d)", re.I)
REVISED = re.compile(
    _NL + r"(?:(FINAL\s+)?REVISED(?:\s+EDITION)?|R\s*[.:]?\s*E)\s*[.:]?\s*,?\s*" + _YEAR + r"(?!\d)", re.I
)
SUPPLEMENT = re.compile(_NL + r"(?:A\s*\.\s*S\s*\.?|ANNUAL\s+SUPPLEMENT(?:\s+OF)?)\s*" + _YEAR + r"?", re.I)


def _plain(text: str) -> str:
    """A title or file name with its separators as spaces ('GN_NO._67_OF_2025.pdf')."""
    text = re.sub(r"\.(pdf|docx?)$", "", text or "", flags=re.I)
    return " ".join(re.sub(r"[_+]|(?<=[A-Za-z0-9.])-(?=[A-Za-z0-9])", " ", text).split())


def gn_number(text: str) -> tuple[str | None, int | None]:
    """('253', 2025) for 'GOVERNMENT NOTICE NO. 253 OF 2025', ('158B', None) for 'GN158B-...'."""
    m = GN.search(_plain(text))
    if not m:
        return None, None
    return str(int(m.group(1))) + (m.group(2) or "").upper(), int(m.group(3)) if m.group(3) else None


def act_number(text: str) -> tuple[str | None, int | None]:
    """('7', 2026) for 'ACT, NO. 7 OF 2026' or 'Nam. 9 ya 2023' (a Government Notice's number aside)."""
    m = ACT_NO.search(GN.sub(" ", _plain(text)))
    return (str(int(m.group(1))), int(m.group(2))) if m else (None, None)


def cap_of(text: str) -> str | None:
    m = CAP.search(_plain(text))
    return m.group(1).upper() if m else None


def version_of(text: str) -> str | None:
    """'R.E. 2023 A.S. 2025', 'R.E. 2022', 'revised 2020' or 'A.S. 2025' as a title or file name says."""
    plain = _plain(text)
    parts = []
    m = REVISED.search(plain)
    if m:
        parts.append(f"revised {m.group(2)}" if m.group(1) else f"R.E. {m.group(2)}")
    s = SUPPLEMENT.search(plain)
    if s:
        parts.append(f"A.S. {s.group(1)}" if s.group(1) else "Annual Supplement")
    return " ".join(parts) or None


def title_year(text: str) -> int | None:
    """The year a title names, its numbers' and edition's years aside ('..., ACT, NO. 7 OF 2026' is
    2026 by its number; 'THE INQUESTS ACT, CHAPTER 24 R.E. 2023' names none of its own)."""
    plain = _plain(text)
    bare = SUPPLEMENT.sub(" ", REVISED.sub(" ", CAP.sub(" ", ACT_NO.sub(" ", GN.sub(" ", plain)))))
    return year_in(bare) or act_number(plain)[1] or gn_number(plain)[1]


SW_MONTHS = {
    "januari": 1,
    "februari": 2,
    "machi": 3,
    "aprili": 4,
    "mei": 5,
    "juni": 6,
    "julai": 7,
    "agosti": 8,
    "septemba": 9,
    "oktoba": 10,
    "novemba": 11,
    "disemba": 12,
    "desemba": 12,
}
EN_MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
DATE_WORDS = re.compile(
    r"(?<!\d)(\d{1,2})\s*(?:st|nd|rd|th)?\s+([A-Za-z]{3,10})\.?\s*,?\s*((?:19|20)\d\d)(?!\d)", re.I
)
DATE_DIGITS = re.compile(r"(?<!\d)(\d{1,2})[-/.](\d{1,2})[-/.]((?:19|20)\d\d)(?!\d)")
DATE_ISO = re.compile(r"(?<!\d)((?:19|20)\d\d)-(\d\d)-(\d\d)(?!\d)")


def _month(word: str) -> int | None:
    word = word.lower().rstrip(".")
    if word in SW_MONTHS:
        return SW_MONTHS[word]
    for name, number in EN_MONTHS.items():
        if len(word) >= 3 and name.startswith(word[:3]) and name.startswith(word[: len(name)]):
            return number
    return None


def _iso(y: int, m: int | None, d: int) -> str | None:
    try:
        return date(y, m, d).isoformat() if m else None
    except ValueError:
        return None


def find_date(text: str) -> tuple[str | None, str | None]:
    """(ISO date, the words that gave it) of the first date in a text: '04 December, 2026', '13 Novemba,
    2026', '09th Nov 2020', '30-09-2026' (day first) or '2025-07-01'."""
    text = clean(text)
    for m in DATE_ISO.finditer(text):
        found = _iso(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if found:
            return found, m.group(0)
    for m in DATE_WORDS.finditer(text):
        found = _iso(int(m.group(3)), _month(m.group(2)), int(m.group(1)))
        if found:
            return found, m.group(0)
    for m in DATE_DIGITS.finditer(text):
        found = _iso(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        if found:
            return found, m.group(0)
    return None, None


# the kinds a title names: a Kiswahili title starts with its kind ("Kanuni za ..."); an English one
# names it last in its head ("The ... (Amendment) Regulations, 2025")
SW_KINDS = (
    ("by_law", r"sheria\s+ndogo"),
    ("constitution", r"katiba"),
    ("regulation", r"kanuni"),
    ("order", r"amri"),
    ("notice", r"tangazo|notisi|hati"),
    ("gazette", r"gazeti"),
    ("guideline", r"miongozo|mwongozo|taratibu|utaratibu"),
    ("circular", r"waraka|nyaraka"),
    ("bill", r"muswada"),
    ("act", r"sheria"),
)
KIND_WORDS = (
    ("gazette", r"\bgaz+et+[ei]\b"),
    ("guideline", r"\bpractice notes?\b"),
    (
        "guideline",
        r"\bguidelines?\b|\bguidance(?:\s+notes?)?\b|\bprocedures\b|\bframeworks?\b|\bmanual\b"
        r"|\bcodes?\s+of\s+(?:conduct|practice|ethics)\b|\bstandards\b",
    ),
    ("circular", r"\bcirculars?\b"),
    ("directive", r"\bdirectives?\b"),
    ("notice", r"\bnotices?\b|\bproclamation\b|\bdeclaration\b"),
    ("order", r"\borders?\b"),
    ("rules", r"\brules\b"),
    ("regulation", r"\bregulations?\b"),
    ("ordinance", r"\bordinance\b"),
    ("act", r"\bacts?\b|\bcode\b(?!\s+of\b)"),  # the Civil Procedure Code, the Penal Code: Acts
)
LEADING = re.compile(
    r"^(?:the\s+|a\s+)?(circular|guidelines?|guidance|rules|regulations|directives?|"
    + "|".join(p for _, p in SW_KINDS)
    + r")\b",
    re.I,
)
COMPLEMENT = re.compile(r"\s(?:on|for|to|regarding|concerning|governing|in respect of)\s", re.I)
MADE_LAW = ("act", "ordinance", "constitution", "regulation", "rules", "order", "notice", "by_law")
BILL = re.compile(r"\bbills?\b|\bmuswada\b", re.I)
DRAFT = re.compile(r"\bdrafts?\b|\bproposed\b|\bconsultation\b|\bfor comments?\b|\brasimu\b", re.I)
NOT_LAW = re.compile(
    r"\breports?\b|\btemplates?\b|\bforms?\b|\bchecklist\b|\blists?\b|\bbulletin\b|\bnewsletter\b"
    r"|\bpress release\b|\badvert\w*\b|\bvacanc\w*\b|\btender\w*\b|\bstrateg\w*\b|\bpolicy\b|\bspeech\b"
    r"|\bbudget\b|\bstatement\b|\bfact\s*sheet\b|\bbrochure\b|\bbooklet\b|\bflyer\b|\bopportunit\w*\b"
    r"|\binvestor'?s guide\b|\bcharter\b|\bprices\b|\bglossary\b|\btechnical terms\b|\bpresentation\b"
    r"|\btaarifa\b|\bmkakati\b|\bhotuba\b|\bfomu\b|\bjarida\b|\bistilahi\b|\bjedwali\b",
    re.I,
)
SW_NOT_LAW = re.compile(r"^(?:the\s+)?(?:taarifa|mkakati|hotuba|fomu|jarida|istilahi|jedwali|orodha)\b", re.I)
TREATY = re.compile(r"\bprotocol\b|\bconvention\b|\btreaty\b", re.I)
ZANZIBAR = re.compile(r"\bzanzibar\b", re.I)
ZANZIBAR_LAW = (
    "a law of Zanzibar: Zanzibar is noted only (survey; register scope-073), never fetched without the "
    "owner's decision"
)
EAC = re.compile(r"\bEAC\b|\bEast African Community\b", re.I)
SWAHILI = re.compile(
    r"^(?:the\s+)?(?:sheria|kanuni|katiba|tangazo|gazeti|amri|waraka|nyaraka|mwongozo|miongozo|hati|notisi)\b"
    r"|\b(?:ya|za|wa|la)\s+(?:mwaka|serikali|tanzania)\b",
    re.I,
)
INJECTED = re.compile(
    r"\bunion\s+(?:all\s+)?select\b|\bextractvalue\s*\(|\bconcat\s*\(\s*0x|\bsleep\s*\(\s*\d|\bwaitfor\s+delay\b"
    r"|\bselect\b.+\bfrom\b.+--|\bor\s+\d+\s*=\s*\d+|legianbet|toto\s+togel",
    re.I,
)


def injected(title: str, url: str = "") -> bool:
    """Whether a row is what a hacked page injected (gambling spam, SQL text echoed as a search link)."""
    return bool(SPAM.search(title or "") or INJECTED.search(title or "") or "/search/?q=" in (url or ""))


def words_kind(title: str) -> str | None:
    plain = _plain(title)
    if BILL.search(plain) and not re.search(r"\bacts?\b", plain, re.I):
        return "bill"
    if re.search(r"\bconstitution\b", plain, re.I) and not re.search(r"\bacts?\b", plain, re.I):
        return "constitution"
    lead = LEADING.match(plain)
    if lead:
        word = lead.group(1).lower()
        for kind, pattern in SW_KINDS:
            if re.fullmatch(pattern, word):
                return kind
        for kind, pattern in KIND_WORDS:
            if re.search(pattern, word):
                return kind
    outer = re.sub(r"\([^)]*\)", " ", plain)
    for part in (COMPLEMENT.split(outer, maxsplit=1)[0], outer):
        found = []
        for kind, pattern in KIND_WORDS:
            found += [(m.start(), kind) for m in re.finditer(pattern, part, re.I)]
        if found:
            return max(found)[1]
    found = []  # a Kiswahili kind word later in the title ("MAJINA YA BIASHARA - KANUNI ZA ...")
    for kind, pattern in SW_KINDS:
        found += [
            (m.start(), -len(m.group(0)), kind) for m in re.finditer(rf"\b(?:{pattern})\b", outer, re.I)
        ]
    return min(found)[2] if found else None  # the first, and the longest there ("sheria ndogo", not "sheria")


def kind_of(title: str, also: str | None = None, default: str | None = None) -> tuple[str | None, str | None]:
    """(kind, why_not): what a listing entry is by its title (a Government Notice's own words, the
    notice number aside), else by `also` (an alternative title), else the listing's own kind; `why_not`
    when it is not a law or a regulator's instrument (a draft, a bill, a report or other publication, a
    regional treaty)."""
    plain = _plain(title)
    if DRAFT.search(plain):
        return None, "a draft or consultation paper, not a law as made"
    if SW_NOT_LAW.match(plain):  # "Taarifa ya ... Sheria ya ..." is a report about an Act
        return None, "a report, form, list, advert or other publication, not a law"
    named = words_kind(GN.sub(" ", plain)) or (words_kind(GN.sub(" ", _plain(also))) if also else None)
    if named in ("act", "ordinance") and GN.search(plain):  # "THE KIOSK ACT, (CAP. 80) GN NO. 9": its parent
        own = words_kind(GN.sub(" ", _plain(also))) if also else None
        named = own if own not in (None, "act", "ordinance", "bill") else "notice"
    if named == "bill":
        return None, "a bill, not a law (bills wait for the owner's scope decision)"
    if TREATY.search(plain) and named not in MADE_LAW:
        return None, "a regional treaty or protocol, not Tanzanian law: left for the owner's decision"
    head = COMPLEMENT.split(re.sub(r"\([^)]*\)", " ", plain), maxsplit=1)[0]
    if NOT_LAW.search(head) and named not in MADE_LAW:  # "Guidelines on Reporting ..." is a guideline
        return None, "a report, form, list, advert or other publication, not a law"
    if GN.search(plain) and named in (None, "guideline", "circular"):  # made as a Government Notice
        named = "notice"
    kind = named or default
    if kind is None:
        return None, "the title names no kind of law"
    return kind, None


def parent_act(title: str) -> str | None:
    """The Act a Government Notice's listing names before its number ('THE KIOSK ACT, (CAP. 80) GN NO. 9
    OF 2024' -> 'THE KIOSK ACT, (CAP. 80)'), when it names one."""
    m = GN.search(title or "")
    head = (title or "")[: m.start()].strip(" ,.:;-") if m else ""
    return head if head and words_kind(head) in ("act", "ordinance") else None


def describe(texts: list[str], kind: str, files: list[str] = ()) -> dict:
    """What a title (and its other names, and the file's name) says: its numbers, Cap., edition, year."""
    out: dict = {}
    for where, text in [*(("title", t) for t in texts if t), *(("file name", f) for f in files if f)]:
        gn, gn_year = gn_number(text)
        if gn and "gn_number" not in out:
            out |= {"gn_number": gn, "gn_year": gn_year, "gn_from": where}
        act, act_year = act_number(text)
        if act and "act_number" not in out and kind in ("act", "ordinance"):
            out |= {"act_number": act, "act_year": act_year, "act_from": where}
        cap = cap_of(text)
        if cap and "cap" not in out:
            out |= {"cap": cap, "cap_from": where}
        version = version_of(text)
        if version and "version" not in out:
            out["version"] = version
    year = next((title_year(t) for t in [*texts, *files] if t and title_year(t)), None)
    if kind in ("act", "ordinance") and out.get("act_number"):
        out["number"] = f"Act No. {out['act_number']} of {out['act_year']}"
    elif kind not in ("act", "ordinance", "gazette") and out.get("gn_number"):
        gy = out.get("gn_year") or year
        out["number"] = f"GN No. {out['gn_number']}" + (f" of {gy}" if gy else "")
    elif out.get("cap"):
        out["number"] = f"Cap. {out['cap']}"
    out["year"] = year
    if kind not in ("act", "ordinance", "gazette") and not out.get("gn_number"):
        out.pop("gn_from", None)
    return out


def title_language(title: str) -> str | None:
    """'sw' when the title is in Kiswahili by its words (no other language is guessed)."""
    return "sw" if SWAHILI.search(_plain(title)) else None


DOCUMENT = re.compile(r"\.(pdf|docx?)$", re.I)


# --- Office of the Solicitor General e-Library (DSpace 9) ----------------------------------------

OSG_API = f"{OSG}/server/api"
OSG_PAGE = 20  # 100 a request with files embedded took over 60 seconds (2026-12-06)


def _values(metadata: dict, key: str) -> list[str]:
    return [clean(v.get("value")) for v in metadata.get(key) or [] if clean(v.get("value"))]


def _bitstreams(client, bundle: dict) -> list[dict]:
    embedded = (bundle.get("_embedded") or {}).get("bitstreams") or {}
    streams = (embedded.get("_embedded") or {}).get("bitstreams") or []
    total = int((embedded.get("page") or {}).get("totalElements") or len(streams))
    href = ((bundle.get("_links") or {}).get("bitstreams") or {}).get("href")
    if total > len(streams) and href:
        more = _json(get(client, f"{href}?size=100"))
        streams = (more.get("_embedded") or {}).get("bitstreams") or streams
    return streams


def _trimmed(record: dict) -> dict:
    return {k: v for k, v in record.items() if k not in ("_links", "_embedded")}


def read_osg(source_id: str):
    """A reader for one part of the e-Library: each scope (collection or community) browsed by title,
    100 items a request with their files."""

    def reader(client, found, state: dict, log=print, budget=None) -> None:
        source = SOURCES[source_id]
        by_md5: dict[str, str] = {}
        cursor, dropped = {}, [0]
        for scope, label in source["scopes"].items():
            page, pages, total, seen = 0, 1, 0, set()
            while page < pages:
                url = (
                    f"{OSG_API}/discover/browses/title/items?scope={scope}&size={OSG_PAGE}&page={page}"
                    "&embed=bundles/bitstreams"
                )
                answer = _json(get(client, url))
                info = answer.get("page") or {}
                pages, total = int(info.get("totalPages") or 0), int(info.get("totalElements") or 0)
                for item in (answer.get("_embedded") or {}).get("items") or []:
                    seen.add(item.get("uuid"))
                    osg_item(found, client, item, source_id, label, url, by_md5, dropped)
                page += 1
            cursor[label] = {"total": total, "read": len(seen)}
            if len(seen) != total:
                found.complete = False
                found.notes.append(f"{label}: the e-Library says {total} items; {len(seen)} were read")
            log(f"{source_id}: {label}: {len(seen)} of {total} items")
        if not any(c["read"] for c in cursor.values()):
            raise SourceStopped(f"{source_id}: the e-Library lists nothing in {list(source['scopes'])}")
        if dropped[0]:
            found.notes.append(f"{dropped[0]} items with injected spam titles dropped unread")
        found.cursor = {"scopes": cursor, "items": len(found.items)}

    reader.__name__ = f"read_{source_id.replace('-', '_')}"
    return reader


def _text_files(originals: list[dict], texts: list[dict], stream: dict) -> list[dict]:
    """The extracted-text files DSpace made from this file: by name, or all of them for a single file."""
    stem = re.sub(r"\.pdf$", "", (stream.get("name") or "").strip(), flags=re.I).lower()
    mine = [t for t in texts if stem and (t.get("name") or "").strip().lower().startswith(stem)]
    if not mine and len(originals) == 1:
        mine = texts
    return [{"name": t.get("name"), "size_bytes": t.get("sizeBytes")} for t in mine]


def osg_item(
    found, client, item: dict, source_id: str, label: str, listing_url: str, by_md5: dict, dropped
) -> None:
    """One e-Library item: a ledger item per original file (its name, size and MD5, and the size of the
    text DSpace extracted from it, which shows whether it has a text layer). Two files with one MD5
    (the Kiswahili Constitution's item also holds the English file) are one item, listed twice."""
    source = SOURCES[source_id]
    metadata = item.get("metadata") or {}
    first = lambda key: (_values(metadata, key) or [None])[0]  # noqa: E731
    bundles = ((item.get("_embedded") or {}).get("bundles") or {}).get("_embedded", {}).get("bundles") or []
    originals, texts = [], []
    for bundle in bundles:
        if bundle.get("name") == "ORIGINAL":
            originals += _bitstreams(client, bundle)
        elif bundle.get("name") == "TEXT":
            texts += _bitstreams(client, bundle)
    title = first("dc.title") or clean(item.get("name")) or first("dc.title.alternative")
    title_from = None
    if not title and originals and originals[0].get("name"):  # no title of its own: its file's name
        title, title_from = _plain(originals[0]["name"]), "file name (the item has no title)"
    handle = item.get("handle")
    record_url = f"{OSG}/handle/{handle}" if handle else None
    what = {"handle": handle, "title": title, "collection": label}
    if injected(title):
        dropped[0] += 1
        return
    if item.get("withdrawn") or item.get("inArchive") is False:
        found.reject("withdrawn or not in the archive", **what)
        return
    why = sane_title(title)
    if why:
        found.reject(why, **what)
        return
    alternative = first("dc.title.alternative")
    subjects = _values(metadata, "dc.subject")
    kind, why_not = kind_of(title, alternative, source["default_kind"])
    if why_not:
        found.reject(why_not, **what)
        return
    issued = first("dc.date.issued")
    abstract = first("dc.description.abstract")
    said = describe([title, alternative, *subjects], kind)
    version = said.pop("version", None) or (
        "revised edition (the abstract says so)" if re.search(r"\brevised\b", abstract or "", re.I) else None
    )
    details = {
        "title": title,
        "title_from": title_from,
        "alternative_title": alternative,
        "parent_act": parent_act(title) if kind not in ("act", "ordinance") else None,
        "citation": first("dc.identifier.citation"),
        "abstract": abstract[:2000] if abstract else None,
        "description": (first("dc.description") or "")[:2000] or None,
        **said,
        "date_issued": issued,
        # a revised chapter's date issued is its deposit, not its year
        "year": said.get("year") or (year_in(issued or "") if not said.get("cap") else None),
        "issue_number": next(
            (ISSUE.search(t).group(1) for t in [title, alternative, *subjects] if t and ISSUE.search(t)), None
        )
        if kind == "gazette"
        else None,
        "volume": next((f"Mwaka wa {VOLUME.search(t).group(1)}" for t in subjects if VOLUME.search(t)), None)
        if kind == "gazette"
        else None,
        "authors": _values(metadata, "dc.contributor.author"),
        "publisher": first("dc.publisher"),
        "language_as_listed": first("dc.language.iso"),
        "title_language": title_language(title),
        "subjects": subjects,
        "issn": first("dc.identifier.issn"),
        "series": first("dc.relation.ispartofseries"),
        "item_type": first("dc.type"),
        # an Act Supplement item with no Act number of its own (a chapter filed there) says no version
        "version": version
        or (None if source["version"] == "as enacted" and not said.get("act_number") else source["version"]),
        "handle": handle,
        "collection": label,
        "source_name": source["name"],
        "last_modified": item.get("lastModified"),
    }
    if details["year"] is None:
        details.pop("year")
    raw = {"item": _trimmed(item), "files": [_trimmed(b) for b in originals]}
    if ZANZIBAR.search(f"{title} {label}"):
        found.no_file(kind, details, ZANZIBAR_LAW, record_url=record_url, listing_url=listing_url)
        return
    if not originals:
        found.no_file(kind, details, "the item has no file", record_url=record_url, listing_url=listing_url)
        return
    for stream in originals:
        uuid = stream.get("uuid") or ""
        name = stream.get("name") or ""
        if not re.fullmatch(r"[0-9a-f-]{36}", uuid):
            found.reject("a file without a repository id", **what, file=name)
            continue
        if re.search(r"\.(jpe?g|png|gif|xlsx?|csv|zip|txt)$", name, re.I):
            found.reject("not a document file", **what, file=name)
            continue
        url = f"{OSG_API}/core/bitstreams/{uuid}/content"
        checksum = stream.get("checkSum") or {}
        md5 = checksum.get("value")
        size = stream.get("sizeBytes")
        text_files = _text_files(originals, texts, stream)
        file_cap = cap_of(name)
        file = {
            "name": name,
            "size_bytes": size,
            "checksum": md5,
            "checksum_algorithm": checksum.get("checkSumAlgorithm"),
            "sequence": stream.get("sequenceId"),
            "text_files": text_files or None,
            "text_layer_bytes": max((t["size_bytes"] or 0 for t in text_files), default=None),
            "cap": file_cap,
            "version": version_of(name),
        }
        own = dict(details)
        if file_cap and details.get("cap") and file_cap != details["cap"]:
            own["file_mismatch"] = f"the file's name names Cap. {file_cap}; the title, Cap. {details['cap']}"
        if not own.get("cap") and file_cap and kind == "act":
            own |= {
                "cap": file_cap,
                "cap_from": "file name",
                "number": own.get("number") or f"Cap. {file_cap}",
            }
        if (
            kind not in ("act", "ordinance", "gazette") and own.get("gn_number") and not own.get("gn_year")
        ):  # the year from the file's name, else its date
            gn_year = gn_number(name)[1] or own.get("year") or year_in(issued or "")
            own |= {
                "gn_year": gn_year,
                "number": f"GN No. {own['gn_number']}" + (f" of {gn_year}" if gn_year else ""),
            }
            if own["number"] != details.get("number"):
                own["number_from"] = "file name or date issued"
        listed = {**own, "file": {k: v for k, v in file.items() if v not in (None, [])}, "size_bytes": size}
        same = by_md5.get(md5) if md5 else None
        found.add(
            same or url,
            kind,
            listed,
            raw=raw,
            listing_url=listing_url,
            record_url=record_url,
            alternates=[url] if same else None,
            refused=refusal(client, url),
        )
        if md5 and not same:
            by_md5[md5] = url


# --- pages of linked files (the e-Government CMS sites, TRA, the Bank of Tanzania) ------------------

ASIDE = re.compile(
    r"pressside|sidebar|side-bar|footer|marquee|scrolling-text|navbar|nav__|dropdown|menu", re.I
)
BOILER = re.compile(r"\b(?:Download|Pakua|Imewekwa|Posted\s+On|Read\s+more|Soma\s+zaidi|View)\b", re.I)
HEADS = "h1, h2, h3, h4, h5, h6, .card-title, .level-title"
MOST_PAGES = 80  # of one listing (10 a page: the Attorney General's Acts are about 40)


def aside(link) -> bool:
    """Whether a link is in a page's menus, side lists, scrolling bar or footer, not its listing."""
    for parent in link.parents:
        if parent.name in ("footer", "nav", "header", "marquee", "aside"):
            return True
        marks = " ".join(parent.get("class") or []) + " " + (parent.get("id") or "")
        if ASIDE.search(marks):
            return True
    return False


def _is_date(text: str) -> tuple[str | None, str | None]:
    """A text that is only a date (with 'Posted On' or 'Imewekwa' before it)."""
    bare = clean(BOILER.sub(" ", text))
    found, words = find_date(bare)
    if found and len(re.findall(r"[A-Za-z]", bare.replace(words, ""))) <= 3:
        return found, text
    return None, None


def link_entry(link) -> dict:
    """A file link's title and date: its heading, or its words without the date and buttons."""
    full = clean(link.get_text(" "))
    posted, date_text = None, None
    for el in link.find_all(["small", "div", "span", "p", "time"]):
        posted, date_text = _is_date(clean(el.get_text(" ")))
        if posted:
            break
    if not posted:
        row = link.find_parent("tr")
        for cell in row.find_all(["td", "th"]) if row is not None else []:
            if link not in cell.descendants:
                posted, _ = _is_date(clean(cell.get_text(" ")))
                if posted:
                    break
    heading = next((clean(h.get_text(" ")) for h in link.select(HEADS) if clean(h.get_text(" "))), None)
    title = heading or (full.replace(date_text, " ") if date_text else full)
    title = clean(BOILER.sub(" ", title)).strip(" -–|")
    return {"title": title, "date": posted, "link_text": full if full != title else None}


def _page_number(url: str) -> int | None:
    values = parse_qs(urlsplit(url).query).get("page")
    return int(values[0]) if values and values[0].isdigit() else None


def read_pages(source_id: str):
    """A reader for a source whose listing is pages of linked files (its "pages", each with the kind its
    entries have when their titles name none), each page's ?page=N pages followed."""

    def reader(client, found, state: dict, log=print, budget=None) -> None:
        source = SOURCES[source_id]
        seen_rejects: set = set()
        cursor, counts = {}, {"outside the listing, naming no law": 0, "injected": 0, "left-out tab": 0}
        for name, page in source["pages"].items():
            start = page["url"]
            queue, read, kept = [start], [], 0
            while queue and len(read) < MOST_PAGES:
                url = queue.pop(0)
                if url in read:
                    continue
                read.append(url)
                soup = _soup(get(client, url))
                kept += page_items(found, client, soup, url, name, page, source_id, seen_rejects, counts)
                for a in soup.find_all("a", href=True):
                    nxt = address(url, a["href"])
                    if (
                        urlsplit(nxt).path.rstrip("/") == urlsplit(start).path.rstrip("/")
                        and urlsplit(nxt).hostname == urlsplit(start).hostname
                        and _page_number(nxt)
                        and nxt not in read
                        and nxt not in queue
                        and not (_page_number(nxt) == 1 and start in read)
                    ):
                        queue.append(nxt)
            if queue:
                found.complete = False
                found.notes.append(f"{name}: stopped after {MOST_PAGES} pages")
            cursor[name] = {"pages": len(read), "documents": kept}
            log(f"{source_id}: {name}: {kept} documents on {len(read)} page(s)")
            if not kept:
                found.notes.append(f"{name} ({start}) lists no document")
        if not found.items and not found.without_file:
            raise SourceStopped(f"{source_id}: no page lists a document: the pages changed")
        if counts["injected"]:
            found.notes.append(f"{counts['injected']} injected rows (spam or SQL text) dropped unread")
        if counts["outside the listing, naming no law"]:
            found.notes.append(
                f"{counts['outside the listing, naming no law']} links in menus or side lists that name no "
                "law left out"
            )
        found.cursor = {"pages": cursor, "items": len(found.items)}

    reader.__name__ = f"read_{source_id.replace('-', '_')}"
    return reader


def page_items(
    found, client, soup, page_url: str, name: str, page: dict, source_id: str, seen_rejects: set, counts: dict
) -> int:
    source = SOURCES[source_id]
    hosts = set(source["file_hosts"])
    within = source.get("within")
    panes = source.get("panes") or {}
    # a panel every page repeats (FIU's folders of all its documents), not this page's listing
    left_out = {id(el) for el in soup.select(source["leave_out"])} if source.get("leave_out") else set()
    zanzibar = re.compile(source["zanzibar"], re.I) if source.get("zanzibar") else None
    groups: dict[str, list] = {}
    for link in soup.find_all("a", href=True):
        if left_out and any(id(p) in left_out for p in link.parents):
            continue
        href = link["href"].strip()
        if not href or href.startswith(("#", "mailto:", "javascript:")):
            continue
        url = address(page_url, href)
        if not DOCUMENT.search(urlsplit(url).path):
            continue
        groups.setdefault(url, []).append(link)
    kept = 0
    for url, links in groups.items():
        entries = [(link, link_entry(link)) for link in links]
        link, entry = max(entries, key=lambda e: len(e[1]["title"]))
        posted = next((e["date"] for _, e in entries if e["date"]), None)
        title = entry["title"]
        if injected(title, url):
            counts["injected"] += 1
            continue
        in_listing = (
            any(lk.find_parent(within) is not None for lk in links)
            if within
            else not all(aside(lk) for lk in links)
        )
        default = page.get("kind")
        pane = next(
            (
                p
                for lk in links
                for p in lk.parents
                if p.get("id") in panes or p.get("id") in source.get("left_out_panes", [])
            ),
            None,
        )
        if pane is not None:
            if pane.get("id") in source.get("left_out_panes", []):
                counts["left-out tab"] += 1
                continue
            default = panes[pane.get("id")]
        laws_only = page.get("laws_only") or not in_listing
        what = {"url": url, "title": title, "page": name}
        if laws_only:
            if words_kind(GN.sub(" ", _plain(title))) not in MADE_LAW or kind_of(title)[1]:
                counts["outside the listing, naming no law"] += 1
                continue
        elif page.get("keep") and not re.search(page["keep"], title, re.I):
            # a page that mixes the regulator's rules with its policies, plans and teaching material
            if url not in seen_rejects:
                seen_rejects.add(url)
                found.reject(page["keep_why"], **what)
            continue
        why = on_path(url, hosts, r".") or sane_title(title)
        if not why and not title:
            why = "no title"
        if why:
            if url not in seen_rejects:
                seen_rejects.add(url)
                found.reject(why, **what)
            continue
        kind, why_not = kind_of(title, None, None if laws_only else default)
        if why_not:
            if url not in seen_rejects:
                seen_rejects.add(url)
                found.reject(why_not, **what)
            continue
        if kind not in found.types:
            kind = default or "guideline"
        said = describe([title], kind, [file_name(url)])
        listed = {
            "title": title,
            "link_text": entry["link_text"],
            **said,
            "version": page.get("version") or said.get("version"),
            "date_posted": posted,
            "year": said.get("year") or (find_date(title)[0] or "")[:4] or None,
            "title_language": title_language(title),
            "regional": "EAC" if EAC.search(title) else None,
            "file_name": file_name(url),
            "page": name,
            "publisher": source["publisher"],
        }
        if isinstance(listed["year"], str):
            listed["year"] = int(listed["year"])
        if kind == "gazette":
            listed["issue_date"] = find_date(title)[0] or posted
            listed["year"] = listed["year"] or (
                int(listed["issue_date"][:4]) if listed["issue_date"] else None
            )
        if pane is not None:
            listed["tab"] = pane.get("id")
        row = link.find_parent(["tr", "li"]) or link
        if ZANZIBAR.search(title) or (zanzibar and zanzibar.search(f"{title} {file_name(url)}")):
            if url not in seen_rejects:
                seen_rejects.add(url)
                found.no_file(kind, {**listed, "file_url": url}, ZANZIBAR_LAW, listing_url=page_url)
            continue
        found.add(url, kind, listed, raw=fragment(row), listing_url=page_url, refused=refusal(client, url))
        kept += 1
    return kept


# --- TCRA: document cards, 12 a page --------------------------------------------------------------

TCRA = "https://www.tcra.go.tz"
TCRA_MOST_PAGES = 30


def tcra_pagination(soup) -> tuple[int | None, int | None]:
    """(pages, documents) the page states: from its Nuxt data (a devalue array whose objects hold the
    indices of their values: {"page": 168, "pageCount": 169, "total": 120} -> data[169], data[120]), or
    else from its page buttons ("Page 3"); (None, None) when it states neither."""
    import json

    script = soup.find("script", id="__NUXT_DATA__")
    try:
        data = json.loads(script.string) if script is not None and script.string else []
    except ValueError:
        data = []
    for entry in data if isinstance(data, list) else []:
        if isinstance(entry, dict) and {"pageCount", "total"} <= set(entry):
            try:
                count, total = data[entry["pageCount"]], data[entry["total"]]
            except (IndexError, TypeError):
                break
            if isinstance(count, int) and isinstance(total, int):
                return count, total
    buttons = [
        int(b.get("value")) for b in soup.select("button[data-type=page]") if (b.get("value") or "").isdigit()
    ]
    return (max(buttons), None) if buttons else (None, None)


def read_tcra(client, found, state: dict, log=print, budget=None) -> None:
    source = SOURCES["tcra"]
    cursor = {}
    for name, page in source["pages"].items():
        soup = _soup(get(client, page["url"]))
        count, total = tcra_pagination(soup)
        cards = tcra_cards(found, client, soup, page["url"], name, page["kind"])
        number = 1
        if count is None and cards:  # the page states no page count: only its first page is read
            found.complete = False
            found.notes.append(f"{name}: the page gives no page count; only its first page was read")
        while number < min(count or 1, TCRA_MOST_PAGES):
            number += 1
            url = f"{page['url']}?page={number}"
            cards += tcra_cards(found, client, _soup(get(client, url)), url, name, page["kind"])
        if count and count > TCRA_MOST_PAGES:
            found.complete = False
            found.notes.append(f"{name}: {count} pages; stopped after {TCRA_MOST_PAGES}")
        if total is not None and cards != total:
            found.notes.append(f"{name}: the page counts {total} documents; {cards} cards were read")
        cursor[name] = {"pages": number, "cards": cards, "total": total}
        log(f"tcra: {name}: {cards} cards of {total}")
    if not any(c["cards"] for c in cursor.values()):
        raise SourceStopped("tcra: no page shows a document card: the pages changed")
    found.cursor = {"pages": cursor, "items": len(found.items)}


def tcra_cards(found, client, soup, page_url: str, name: str, default: str) -> int:
    cards = soup.select("[data-testid=document-card]")
    for card in cards:
        head = card.select_one("[data-testid=document-card-title]")
        title = clean(head.get_text(" ")) if head is not None else ""
        record_url = address(page_url, head["href"]) if head is not None and head.get("href") else None
        posted = None
        for span in card.find_all("span"):
            posted, _ = _is_date(clean(span.get_text(" ")))
            if posted:
                break
        download = next(
            (
                a
                for a in card.find_all("a", href=True)
                if DOCUMENT.search(urlsplit(address(page_url, a["href"])).path)
            ),
            None,
        )
        what = {"title": title, "page": name, "record_url": record_url}
        if injected(title):
            continue
        why = sane_title(title)
        kind, why_not = kind_of(title, None, default)
        if why or why_not:
            found.reject(why or why_not, **what)
            continue
        listed_name = download.get("download") if download is not None else None
        said = describe(
            [title],
            kind,
            [listed_name or ""] + ([file_name(download["href"])] if download is not None else []),
        )
        listed = {
            "title": title,
            **said,
            "date_posted": posted,
            "title_language": title_language(title),
            "file_name": listed_name,
            "page": name,
            "publisher": SOURCES["tcra"]["publisher"],
        }
        if download is None:
            found.no_file(
                kind, listed, "the card has no download link", record_url=record_url, listing_url=page_url
            )
            continue
        url = address(page_url, download["href"])
        why = on_path(url, set(SOURCES["tcra"]["file_hosts"]), r"^/tovuti/")
        if why:
            found.reject(why, url=url, **what)
            continue
        found.add(
            url,
            kind,
            listed,
            raw=fragment(card),
            listing_url=page_url,
            record_url=record_url,
            refused=refusal(client, url),
        )
    return len(cards)


# --- PDPC: each law's own page --------------------------------------------------------------------

PDPC = "https://pdpc.go.tz"
PDPC_LAW_PAGE = r"^/(?:publications/[a-z0-9-]+|the-personal-data-protection-act-2022)/$"


def read_pdpc(client, found, state: dict, log=print, budget=None) -> None:
    listing = SOURCES["pdpc"]["url"]
    soup = _soup(get(client, listing))
    laws: dict[str, str] = {}
    dropped = 0
    for a in soup.find_all("a", href=True):
        url = address(listing, a["href"])
        text = clean(a.get_text(" "))
        if injected(text, url):
            dropped += 1
            continue
        if on_path(url, {"pdpc.go.tz"}, PDPC_LAW_PAGE) or words_kind(text) not in MADE_LAW:
            continue
        if len(text) > len(laws.get(url, "")):
            laws[url] = text
    if dropped:
        found.notes.append(f"{dropped} injected search links (SQL text) dropped unread")
    if not laws:
        raise SourceStopped(f"no law pages linked at {listing}: the page changed")
    pages = 0
    for record_url, title in laws.items():
        if budget is not None and pages >= budget:
            found.complete = False
            found.notes.append(f"stopped after {budget} law pages (budget)")
            break
        page = _soup(get(client, record_url))
        pages += 1
        files = {
            address(record_url, a["href"])
            for a in page.find_all("a", href=True)
            if re.match(r"^/documents/\d+/[^/]+\.pdf$", urlsplit(address(record_url, a["href"])).path, re.I)
            and urlsplit(address(record_url, a["href"])).hostname == "pdpc.go.tz"
        }
        kind, why_not = kind_of(title, None, "regulation")
        said = describe([title], kind)
        listed = {
            "title": title,
            **said,
            "title_language": title_language(title),
            "publisher": SOURCES["pdpc"]["publisher"],
        }
        if why_not:
            found.reject(why_not, title=title, record_url=record_url)
            continue
        if not files:
            found.no_file(
                kind, listed, "the law's page links no PDF", record_url=record_url, listing_url=listing
            )
            continue
        for url in sorted(files):
            found.add(
                url,
                kind,
                {**listed, "file_name": file_name(url)},
                listing_url=listing,
                record_url=record_url,
                refused=refusal(client, url),
            )
    found.cursor = {"law_pages": pages, "items": len(found.items)}


# --- FCC: the legal frameworks feed ----------------------------------------------------------------


def read_fcc(client, found, state: dict, log=print, budget=None) -> None:
    feed = SOURCES["fcc"]["url"]
    entries = (_json(get(client, feed)) or {}).get("frameworks") or []
    if not entries:
        raise SourceStopped(f"the legal frameworks feed lists nothing at {feed}")
    for entry in entries:
        titles = entry.get("title") or {}
        title = clean(titles.get("en") or titles.get("sw"))
        attachment = entry.get("attachment") or {}
        what = {"title": title, "framework": entry.get("frameworkId")}
        if injected(title):
            continue
        if (entry.get("status") or "published").lower() != "published" or entry.get("published") is False:
            found.reject("not published", **what)
            continue
        why = sane_title(title)
        kind, why_not = kind_of(title, _plain(attachment.get("originalname") or ""), None)
        if why or why_not:
            found.reject(why or why_not, **what)
            continue
        description = (entry.get("description") or {}).get("en")
        said = describe([title], kind, [attachment.get("originalname") or ""])
        listed = {
            "title": title,
            "title_sw": clean(titles.get("sw")) if clean(titles.get("sw")) != title else None,
            **said,
            "long_title": clean(description) if clean(description) != title else None,
            "file_name": attachment.get("originalname"),
            "size_bytes": attachment.get("size"),
            "mime_type": attachment.get("mimetype"),
            "date_published": (entry.get("datePublished") or "")[:10] or None,
            "last_modified": entry.get("lastModified"),
            "framework_id": entry.get("frameworkId"),
            "title_language": title_language(title),
            "publisher": SOURCES["fcc"]["publisher"],
        }
        if not attachment.get("url"):
            found.no_file(kind, listed, "the entry has no attachment", listing_url=feed)
            continue
        url = address(feed, https(attachment["url"]))
        why = on_path(url, {"www.fcc.go.tz"}, r"^/attachments/attachment-\d+-")
        if why:
            found.reject(why, url=url, **what)
            continue
        found.add(url, kind, listed, raw=entry, listing_url=feed, refused=refusal(client, url))
    found.cursor = {"entries": len(entries), "items": len(found.items)}


# --- held sources --------------------------------------------------------------------------------


def held(source_id: str):
    def reader(client, found, state: dict, log=print, budget=None) -> None:
        raise SourceStopped(f"{source_id} is held: {SOURCES[source_id]['held']}")

    reader.__name__ = f"held_{source_id.replace('-', '_')}"
    return reader


READERS = {
    **{s: read_osg(s) for s in SOURCES if s.startswith("osg-") and not SOURCES[s].get("held")},
    **{s: read_pages(s) for s in SOURCES if SOURCES[s].get("pages") and s != "tcra"},
    "tcra": read_tcra,
    "pdpc": read_pdpc,
    "fcc": read_fcc,
    **{s: held(s) for s in SOURCES if SOURCES[s].get("held")},
}
