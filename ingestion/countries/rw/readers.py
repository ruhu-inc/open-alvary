"""How each Rwandan regulator's listing is read (ingestion.countries.rw). A reader asks only for listing
pages and data feeds, never a document; it records each listed document once, with what its listing
says normalised ("listed") and the source's own record ("raw"), and logs what it leaves out and why."""

import re
from urllib.parse import quote, urljoin

from ingestion.catalogue_engine import _json, _ok, clean, file_name, on_path, sane_title, to_date, year_in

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


READERS = {"bnr": read_bnr}
