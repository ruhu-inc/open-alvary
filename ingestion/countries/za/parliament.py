"""Parliament of the Republic of South Africa: its Acts list (1994-2026), from the JSON feed the Acts
page loads (/actsjson), which honours perPage: the whole list in one request. It is the completeness
check beside gov.za. Each row's file is at /storage/app/media/Acts/{year}/…pdf. The survey's HEAD
requests on these files answered HTTP 500, so no size is stated. Feed faults are recorded, not hidden:
a number that repeats the year ('Act 2003 of 2003') or lacks it ('Act 39 of ') is read from the file
name where that gives it, with the feed's own words kept beside."""

import re
from urllib.parse import quote, unquote, urljoin

from ingestion.catalogue_engine import SourceStopped, _json, clean, file_name, on_path, sane_title, to_date

from .languages import code_of

BASE = "https://www.parliament.gov.za"
PER_PAGE = 2000  # the survey saw the feed honour it; the whole list (1,518) in one request
FEED = f"{BASE}/actsjson?page=1&perPage={PER_PAGE}&offset=0"
HOSTS = {"www.parliament.gov.za"}
FILE_PATH = r"^/storage/app/media/Acts/.+\.pdf$"
NUMBER = re.compile(r"^Act\s+(\d+[A-Z]?)\s+of\s*((?:18|19|20)\d\d)?\s*$", re.I)
FROM_FILE = re.compile(r"Act_(?:No_)?0*(\d+)_of[_ ]?((?:19|20)\d\d)", re.I)
SIZE_UNKNOWN = "unknown: the survey's HEAD requests on these files answered HTTP 500"


def file_url(location: str) -> str:
    return f"{BASE}/storage/app/media" + quote(unquote(location), safe="/")


def read_acts(client, found, state: dict, log=print, budget=None) -> None:
    feed = _json(client.get(FEED))
    if not isinstance(feed, dict) or not isinstance(feed.get("records"), list):
        raise SourceStopped(f"the feed at {FEED} has no records list")
    records, total = feed["records"], int(feed.get("totalRecordCount") or 0)
    log(f"parliament-acts: {len(records)} of {total} rows")
    if len(records) != total:
        found.complete = False
        found.notes.append(f"the feed says {total} rows; {len(records)} came")
    for record in records:
        act(found, record, FEED)
    found.cursor = {"total_record_count": total, "rows_read": len(records)}


def act(found, record: dict, listing_url: str) -> None:
    title = clean(record.get("name"))
    location = (record.get("file_location") or "").strip()
    number_as_listed = clean(record.get("number"))
    year_as_listed = clean(record.get("year"))
    listed = {
        "title": title,
        "number_as_listed": number_as_listed,
        "year_as_listed": year_as_listed,
        "feed_date": to_date(record.get("date")),
        "feed_date_note": "unlabelled in the feed (assent or publication)" if record.get("date") else None,
        "language": code_of(record.get("language") or ""),
        "language_as_listed": clean(record.get("language")),
        "feed_id": record.get("id"),
        "feed_type": clean(record.get("type")),
        "size_bytes": None,
        "size": SIZE_UNKNOWN,
    }
    number, year = None, int(year_as_listed) if year_as_listed.isdigit() else None
    if m := NUMBER.match(number_as_listed):
        number = m.group(1)
        year = year or (int(m.group(2)) if m.group(2) else None)
    from_file = FROM_FILE.search(unquote(location))
    faults = []
    if from_file:
        file_number, file_year = from_file.group(1), int(from_file.group(2))
        if number and year and number == str(year) and file_number != number:
            faults.append(f"the feed's number repeats the year; the file name gives Act {file_number}")
            number = file_number
        if not year:
            faults.append(f"the feed gives no year; the file name gives {file_year}")
            year = file_year
        if not number:
            number = file_number
        if (number, year) != (file_number, file_year) and not faults:
            listed["file_name_says"] = f"Act {file_number} of {file_year}"
    listed.update(
        act_number=number,
        year=year,
        citation=f"Act {number} of {year}" if number and year else None,
        feed_faults=faults or None,
    )
    why = sane_title(title)
    if why:
        found.reject(why, title=title, raw=record)
        return
    if not location:
        found.no_file("act", listed, "the feed gives no file", listing_url=listing_url)
        return
    url = file_url(location)
    why = on_path(url, HOSTS, FILE_PATH)
    if why:
        found.reject(why, url=url, title=title)
        return
    links = re.findall(r'href="([^"]+)"', record.get("details") or "")
    alternates = [u for u in (urljoin(BASE, quote(unquote(h), safe="/:")) for h in links) if u != url]
    found.add(
        url,
        "act",
        {**listed, "file_name": file_name(url)},
        raw=record,
        listing_url=listing_url,
        alternates=alternates or None,
    )
