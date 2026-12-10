"""How each regional source's listing is read (ingestion.countries.ohada). A reader asks only for listing
pages, data feeds, library records and robots.txt, never a document; it records each listed document
once, with what its listing says normalised ("listed") and the source's own record ("raw"), and logs
what it leaves out and why. Files off the bodies' own hosts (Google Drive, SharePoint) are listed
without a file and never requested; a file under a path robots.txt disallows is listed as refused."""

import re
import unicodedata
from urllib.parse import parse_qs, unquote, urlsplit

from ingestion import polite
from ingestion.catalogue_engine import (
    Failures,
    SourceStopped,
    _json,
    _ok,
    _soup,
    clean,
    file_name,
    https,
    on_path,
    sane_title,
    to_date,
    year_in,
)
from ingestion.countries.gh.readers import _stem_key, address, document_or_reason, mark_reuploads, refusal

from .sources import SOURCES

# --- what a French (or English) listing says -------------------------------------------------------

FR_MONTHS = {
    "janvier": 1,
    "fevrier": 2,
    "mars": 3,
    "avril": 4,
    "mai": 5,
    "juin": 6,
    "juillet": 7,
    "aout": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "decembre": 12,
}
FR_DATE = re.compile(
    r"(?<!\d)(\d{1,2})\s*(?:er|e|ème)?\s+(" + "|".join(FR_MONTHS) + r")\.?\s+((?:18|19|20)\d\d)(?!\d)", re.I
)
EN_DATE = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+"
    r"(\d{1,2})(?:st|nd|rd|th)?,?\s+((?:18|19|20)\d\d)\b",
    re.I,
)
EN_DMY = re.compile(
    r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?\s+(January|February|March|April|May|June|July|August|September|October"
    r"|November|December),?\s+((?:18|19|20)\d\d)\b",
    re.I,
)
NUMERIC_DATE = re.compile(r"(?<!\d)(\d{1,2})[/.](\d{1,2})[/.]((?:18|19|20)\d\d)(?!\d)")
ISO_DATE = re.compile(r"(?<!\d)((?:18|19|20)\d\d)-(\d\d)-(\d\d)(?!\d)")
FR_MONTH_YEAR = re.compile(
    r"\b(janv|févr|fevr|mars|avr|mai|juin|juil|août|aout|sept|oct|nov|déc|dec)[a-zéû]*\.?\s+((?:19|20)\d\d)\b",
    re.I,
)


def plain(text: str) -> str:
    """Text without its accents, lower case ('Décembre' as 'decembre')."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def fr_date(text) -> str | None:
    """The first date a French or English text gives, as an ISO date: '1er janvier 2027', '15 décembre
    2010', 'November 23, 2017', '17/10/2008', '2026-12-04'."""
    if not text:
        return None
    t = plain(str(text))
    found = []
    m = FR_DATE.search(t)
    if m:
        found.append((m.start(), f"{int(m.group(1))} {m.group(2)} {m.group(3)}", FR_MONTHS[m.group(2)]))
    m = EN_DATE.search(t)
    if m:
        found.append((m.start(), to_date(f"{m.group(1)} {m.group(2)} {m.group(3)}"), None))
    m = EN_DMY.search(t)
    if m:
        found.append((m.start(), to_date(f"{m.group(1)} {m.group(2)} {m.group(3)}"), None))
    m = NUMERIC_DATE.search(t)
    if m:
        found.append((m.start(), to_date(f"{m.group(1)}/{m.group(2)}/{m.group(3)}"), None))
    m = ISO_DATE.search(t)
    if m:
        found.append((m.start(), to_date(m.group(0)), None))
    for _, value, month in sorted(found, key=lambda f: f[0]):
        if month:  # a French date
            day, _, year = value.split()
            iso = to_date(f"{int(day)}/{month}/{year}")
        else:
            iso = value
        if iso:
            return iso
    return None


def fr_month(text) -> str | None:
    """'Nov. 2016' as '2016-11' (a month and year with no day)."""
    m = FR_MONTH_YEAR.search(plain(str(text or "")))
    if not m:
        return None
    month = next(n for name, n in FR_MONTHS.items() if name.startswith(plain(m.group(1))[:3]))
    return f"{m.group(2)}-{month:02d}"


LANGUAGES = {
    "fr": "French",
    "en": "English",
    "es": "Spanish",
    "pt": "Portuguese",
    "ar": "Arabic",
}
FRENCH_SITE = "the body's French pages (it publishes its texts in French)"
OHADA_FRENCH = "the portal's French pages (French prevails: OHADA Treaty, art. 42 as revised)"


def number_in(title: str) -> str | None:
    """An instrument's own number: 'Instruction n° 033-12-2026' -> '033-12-2026', 'Directive n° 02/2015/CM/
    UEMOA' -> '02/2015/CM/UEMOA', 'Règlement N°002-26' -> '002-26'."""
    m = re.search(r"\bn\s*[°º]\s*([0-9][\w/.-]*\w)", title or "", re.I)
    return m.group(1) if m else None


def organ_of(number: str | None, kind: str) -> str | None:
    """The body that made a BCEAO-listed text, as its number or type says."""
    upper = (number or "").upper()
    if "CM/UEMOA" in upper:
        return "Conseil des Ministres de l'UEMOA"
    if "CM/UMOA" in upper:
        return "Conseil des Ministres de l'UMOA"
    if "COM/UEMOA" in upper:
        return "Commission de l'UEMOA"
    if kind in ("instructions", "regulatory_notice"):
        return "BCEAO"
    return None


def size_in(text: str) -> int | None:
    """A size as a page states it ('10 Mo', '12 858 Ko', '12.741 Mo', '20.5Mo') in bytes (1 Ko = 1,024)."""
    m = re.search(r"(\d[\d\s.,]*)\s*(Ko|Mo|Go|KB|MB|GB)\b", text or "", re.I)
    if not m:
        return None
    figure = re.sub(r"\s", "", m.group(1))
    unit = m.group(2).lower()[0]
    if unit == "k" and re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", figure):
        figure = re.sub(r"[.,]", "", figure)  # '12.858 Ko': a thousands separator
    try:
        value = float(figure.replace(",", "."))
    except ValueError:
        return None
    return int(value * {"k": 1024, "m": 1024**2, "g": 1024**3}[unit])


def wp_feed(client, base: str) -> list[tuple[dict, str]]:
    """Every entry of a WordPress data feed, page by page (x-wp-totalpages), with the address it came from."""
    out, page, pages = [], 1, 1
    while page <= pages:
        url = f"{base}&page={page}"
        answer = _ok(client.get(url))
        pages = int(answer.headers.get("x-wp-totalpages") or 1)
        entries = _json(answer)
        if not isinstance(entries, list):
            raise SourceStopped(f"not a list of entries at {url}")
        out += [(entry, url) for entry in entries]
        page += 1
    return out


def _post_raw(post: dict) -> dict:
    """A post as the feed gives it, without its content (kept whole in the run's answers)."""
    return {k: v for k, v in post.items() if k != "content"}


def _soup_of(html: str):
    from bs4 import BeautifulSoup

    return BeautifulSoup(html or "", "html.parser")


OHADA_HOSTS = {"www.ohada.org", "ohada.org"}


# --- OHADA: the treaties (web text) ---------------------------------------------------------------


def read_ohada_treaties(client, found, state: dict, log=print, budget=None) -> None:
    posts = wp_feed(client, SOURCES["ohada-treaties"]["url"])
    for post, listing_url in posts:
        title = clean((post.get("title") or {}).get("rendered"))
        link = https(post.get("link") or "")
        what = {"url": link, "title": title}
        why = on_path(link, OHADA_HOSTS, r"^/[a-z0-9%_-]+/?$") or sane_title(title)
        if why:
            found.reject(why, **what)
            continue
        if not plain(title).startswith("traite"):
            found.reject("not a treaty (the category's other reference text)", **what)
            continue
        text = clean(_soup_of((post.get("content") or {}).get("rendered")).get_text(" "))
        if len(text) < 2000:
            found.reject("the page carries no treaty text", **what)
            continue
        found.add(
            link,
            "treaty",
            treaty_details(title, text, post),
            raw=_post_raw(post),
            listing_url=listing_url,
            record_url=link,
        )
    if not found.items:
        raise SourceStopped("no treaty among the reference texts: the category changed")
    found.cursor = {"posts": len(posts), "treaties": len(found.items)}


def treaty_details(title: str, text: str, post: dict) -> dict:
    adopted = re.search(r"Adopt[ée] le\s+([\d/]+)\s+à\s+([^()]+?)(?:\s*\(([^)]+)\))?\s+Pr[ée]ambule", text)
    signed = re.search(r"Fait à\s+([^,]+),\s+le\s+(\d{1,2}\s+\w+\s+\d{4})", text)
    articles = {int(n) for n in re.findall(r"\bArticle\s+(\d+)\b", text)}
    date = (adopted and fr_date(adopted.group(1))) or (signed and fr_date(signed.group(2)))
    place = (adopted and clean(adopted.group(2))) or (signed and clean(signed.group(1)))
    return {
        "title": title,
        "adopted": date,
        "place": place,
        "year": int(date[:4]) if date else year_in(title),
        "amends": "Traité relatif à l'harmonisation du droit des affaires en Afrique"
        if "revision" in plain(title)
        else None,
        "articles": max(articles) if articles else None,
        "characters": len(text),
        "language": "fr",
        "language_from": OHADA_FRENCH,
        "post_id": post.get("id"),
        "page_modified": post.get("modified"),
        "consolidated": False,
    }


# --- OHADA: the Uniform Acts ------------------------------------------------------------------------

DOC_NUM = re.compile(r"^https?://biblio\.ohada\.org/(?:pmb/opac_css/)?doc_num\.php\?explnum_id=(\d+)$", re.I)
NOTICE = re.compile(
    r"^https?://biblio\.ohada\.org/(?:pmb/opac_css/)?index\.php\?lvl=notice_display&(?:amp;)?id=(\d+)$", re.I
)
ADOPTION = re.compile(
    r"Date (?:et lieu )?d['’]adoption\s*:?\s*(.+?)(?=Date de publication|Date d['’]entr|Entr[ée]e en vigueur|$)"
    r"|Date (?:and place )?of adoption\s*:?\s*(.+?)(?=Date of publication|Date of entry|Entry into force|$)",
    re.I,
)
JO_DATE = re.compile(
    r"Date de publication au (?:Journal Officiel(?: de l['’]OHADA)?|J\.\s*O\.)\s*:?\s*(.*?)"
    r"(?=Date d['’]entr|Entr[ée]e en vigueur|$)"
    r"|Date of publication in the (?:OHADA )?Official (?:Journal|Gazette)(?: of OHADA)?\s*:?\s*(.*?)"
    r"(?=Date of entry|Entry into force|$)",
    re.I,
)
IN_FORCE = re.compile(
    r"(?:Date d['’])?entr[ée]e en vigueur\s*:?\s*(.{0,300})|(?:Date of )?entry into force\s*:?\s*(.{0,300})",
    re.I,
)
NOT_AN_ACT = re.compile(r"application guide|guide d['’]application|\bguide\b", re.I)
TRANSLATION = re.compile(r"unofficial|translation|traduction", re.I)
DRIVE = re.compile(r"^https?://(?:drive|docs)\.google\.com/", re.I)
SHAREPOINT = re.compile(r"^https?://[a-z0-9-]+\.sharepoint\.com/", re.I)


def biblio_file(explnum: str) -> str:
    return f"https://biblio.ohada.org/doc_num.php?explnum_id={int(explnum)}"


def biblio_notice(notice: str) -> str:
    return f"https://biblio.ohada.org/index.php?lvl=notice_display&id={int(notice)}"


def link_kind(href: str) -> tuple[str, str | None]:
    """What a link on an Act's page is: ('file', its address), ('notice', the library record), ('drive', the
    link), or ('other', None) for a link that is neither a file nor a record (a page, an anchor)."""
    href = (href or "").strip()
    if DRIVE.search(href):
        return "drive", href
    if SHAREPOINT.search(href):
        return "sharepoint", href
    m = DOC_NUM.match(href)
    if m:
        return "file", biblio_file(m.group(1))
    m = NOTICE.match(href)
    if m:
        return "notice", biblio_notice(m.group(1))
    url = address("https://www.ohada.org/", href)
    parts = urlsplit(url)
    if (parts.hostname or "").lower() in OHADA_HOSTS and re.search(r"\.(pdf|docx?)$", parts.path, re.I):
        return "file", url
    return "other", None


def act_dates(text: str) -> dict:
    """The dates an Act's page gives (French or English): adoption, place, Journal officiel, entry into force."""
    out: dict = {}
    m = ADOPTION.search(text)
    if m:
        said = clean(m.group(1) or m.group(2))
        out["adopted_text"] = said
        out["adopted"] = fr_date(said)
        place = re.search(r"(?:\bà|\bin)\s+([A-ZÉ][^\d:]*?)\s*(?:\(([^)]+)\))?\s*$", said)
        if place:
            out["place"] = clean(place.group(1)) + (f" ({place.group(2)})" if place.group(2) else "")
    m = JO_DATE.search(text)
    if m:
        out["journal_officiel_date"] = fr_date(m.group(1) or m.group(2))
    m = IN_FORCE.search(text)
    if m:
        said = clean(m.group(1) or m.group(2))
        date = fr_date(said)
        if date:
            out["in_force"] = date
            first = FR_DATE.search(plain(said)) or EN_DATE.search(plain(said)) or NUMERIC_DATE.search(said)
            rest = said[first.end() :].strip() if first else ""
            if rest.lower().startswith(("pour", "for", "et ", "and ")):  # 'pour les comptes personnels ...'
                out["in_force_text"] = re.split(r"(?<=[a-z0-9)])\.\s", said, maxsplit=1)[0][:400]
    return out


PANES = {"elementor-tab-content", "tab-pane", "elementskit-card-body", "ekit-accordion--content"}


def act_parts(html: str) -> tuple[object, list]:
    """An Act page's content as the desktop view shows it, and the parts it hides there (the phone view's
    accordion, which on some pages still carries an earlier version of the Act)."""
    desktop = _soup_of(html)
    for hidden in desktop.select(".elementor-hidden-desktop"):
        hidden.decompose()
    phone = [el for el in _soup_of(html).select(".elementor-hidden-desktop")]
    return desktop, phone


def act_version(part, post: dict, lang: str) -> dict | None:
    """What one part of an Act's page says: its title, dates and file links (each with its role: in the
    presentation beside the dates, or in another tab); None when the part gives no adoption date."""
    text = clean(part.get_text(" "))
    dated = next(
        (
            p
            for p in part.find_all(["p", "div", "h3", "h4"])
            if ADOPTION.search(clean(p.get_text(" "))) and not p.find(["p", "div"])
        ),
        None,
    )
    if dated is None or not ADOPTION.search(text):
        return None
    container = dated.find_parent(
        lambda tag: tag.get("role") == "tabpanel" or bool(PANES & set(tag.get("class") or []))
    )
    presentation = container if container is not None else part
    start = text.find(clean(dated.get_text(" "))[:40])
    dates = act_dates(text[max(start, 0) :] if start >= 0 else text)
    heading = next(
        (
            clean(h.get_text(" "))
            for h in presentation.find_all(["h1", "h2", "h3"])
            if re.match(r"(acte uniforme|uniform act|r[èe]glement)", plain(clean(h.get_text(" "))))
        ),
        None,
    )
    links: dict[str, dict] = {}  # by address: a file the presentation links is the presentation's
    in_presentation = {id(a) for a in presentation.find_all("a", href=True)}
    for a in part.find_all("a", href=True):
        what, url = link_kind(a["href"])
        if what == "other":
            continue
        role = "presentation" if id(a) in in_presentation else "download tab"
        held = links.get(url)
        if held is None or (held["role"] != "presentation" and role == "presentation"):
            links[url] = {
                "what": what,
                "url": url,
                "href": a["href"].strip(),
                "role": role,
                "text": clean(a.get_text(" ")) or (held or {}).get("text", ""),
            }
        elif not held["text"]:
            held["text"] = clean(a.get_text(" "))
    return {"title": heading, "dates": dates, "links": list(links.values()), "lang": lang}


def act_kind(title: str) -> str:
    return "rules" if plain(title).startswith("reglement") or "rules" in plain(title) else "act"


def read_ohada_uniform_acts(client, found, state: dict, log=print, budget=None) -> None:
    source = SOURCES["ohada-uniform-acts"]
    versions: list[dict] = []
    french = wp_feed(client, source["url"])
    for post, listing_url in french:
        versions += post_versions(found, post, listing_url, "fr")
    if not versions:
        raise SourceStopped("no Uniform Act page gives an adoption date: the pages changed")
    english = wp_feed(client, source["english"])
    english_versions = []
    for post, listing_url in english:
        english_versions += post_versions(found, post, listing_url, "en")
    # a file linked only from a download tab, which another version's presentation links, is a page error
    presented = {}
    for version in versions:
        for link in version["links"]:
            if link["role"] == "presentation" and link["what"] == "file":
                presented.setdefault(link["url"], version["key"])
    notices: dict[str, dict | None] = {}
    failures = Failures()
    for version in versions:
        for link in version["links"]:
            act_link(found, client, version, link, presented, notices, failures)
    for version in english_versions:
        for link in version["links"]:
            english_link(found, client, version, link, notices, failures)
    found.cursor = {
        "posts": len(french),
        "english_posts": len(english),
        "versions": len(versions),
        "library_records_read": sum(1 for n in notices.values() if n is not None),
    }


def post_versions(found, post: dict, listing_url: str, lang: str) -> list[dict]:
    """An Act page's versions: the desktop view's, and an earlier one its phone view still carries."""
    title = clean((post.get("title") or {}).get("rendered"))
    link = https(post.get("link") or "")
    what = {"url": link, "title": title, "language": lang}
    why = on_path(link, OHADA_HOSTS, r"^/(?:en/|es/|pt-pt/)?[a-z0-9%_-]+/?$") or sane_title(title)
    if why:
        found.reject(why, **what)
        return []
    desktop, phone = act_parts((post.get("content") or {}).get("rendered"))
    current = act_version(desktop, post, lang)
    if current is None:
        found.reject("the page gives no adoption date (a draft or a study, not an adopted Act)", **what)
        return []
    out = [current]
    for part in phone:
        older = act_version(part, post, lang)
        if (
            older
            and older["dates"].get("adopted")
            and older["dates"].get("adopted") != current["dates"].get("adopted")
        ):
            older["superseded_by"] = current["dates"].get("adopted")
            out.append(older)
    for version in out:
        version.update(
            {
                "post": post,
                "page_title": title,
                "record_url": link,
                "listing_url": listing_url,
                "key": f"{post.get('id')}:{version['dates'].get('adopted')}",
                "in_force_category": 70 in (post.get("categories") or []) and "superseded_by" not in version,
            }
        )
    return out


def act_listed(version: dict, link: dict) -> dict:
    title = version["title"] or version["page_title"]
    dates = version["dates"]
    post = version["post"]
    status = None
    if version.get("superseded_by"):
        status = f"superseded (the page's current version was adopted on {version['superseded_by']})"
    elif version["in_force_category"]:
        status = "in force (the portal's category 'Actes Uniformes en vigueur')"
    return {
        "title": title,
        "short_title": version["page_title"] if version["page_title"] != title else None,
        **dates,
        "year": int(dates["adopted"][:4]) if dates.get("adopted") else year_in(title),
        "enacting_body": "Conseil des Ministres de l'OHADA" if act_kind(title) == "act" else None,
        "status": status,
        "linked_from": link["role"],
        "link_text": link["text"] or None,
        "page_link": link["href"] if link["href"] != link["url"] else None,
        "post_id": post.get("id"),
        "page_modified": post.get("modified"),
    }


def act_link(found, client, version: dict, link: dict, presented: dict, notices: dict, failures) -> None:
    listed = act_listed(version, link)
    kind = act_kind(listed["title"])
    where = {"record_url": version["record_url"], "listing_url": version["listing_url"]}
    if link["what"] in ("drive", "sharepoint"):
        host = urlsplit(link["url"]).hostname
        found.no_file(
            kind,
            {**listed, "off_host_link": link["url"], "language": "fr", "language_from": OHADA_FRENCH},
            f"linked only on {host}, off OHADA's own hosts: never fetched",
            **where,
        )
        return
    files = (
        [(link["url"], {})]
        if link["what"] == "file"
        else notice_files(found, client, link["url"], notices, failures)
    )
    for url, record in files:
        owner = presented.get(url)
        if link["role"] == "download tab" and owner and owner != version["key"]:
            found.reject(
                "a page error: the page's download tab links the file another Act's page presents",
                url=url,
                title=listed["title"],
                record_url=version["record_url"],
            )
            continue
        name = file_name(url) if "doc_num.php" not in url else None
        if NOT_AN_ACT.search(link["text"] or "") or NOT_AN_ACT.search(name or ""):
            found.reject("an application guide, not the Act: left out", url=url, title=listed["title"])
            continue
        why = on_path(
            url, OHADA_HOSTS | {"biblio.ohada.org"}, r"^/(?:attachments/|wp-content/uploads/|doc_num\.php)"
        )
        if why:
            found.reject(why, url=url, title=listed["title"])
            continue
        details = {
            **listed,
            "file_name": name,
            "biblio_explnum_id": int(url.rsplit("=", 1)[1]) if "explnum_id=" in url else None,
            **record,
        }
        details.setdefault("language", "fr")
        details.setdefault("language_from", OHADA_FRENCH)
        found.add(
            url,
            kind,
            details,
            raw=_post_raw(version["post"]),
            refused=refusal(client, url, f"robots.txt of {urlsplit(url).hostname} disallows this file"),
            **where,
        )


def notice_files(found, client, notice_url: str, notices: dict, failures) -> list[tuple[str, dict]]:
    """A library record's files (read once): each doc_num.php link, with what the record says."""
    if notice_url not in notices:
        answer = client.get(notice_url)
        if answer.status != 200:
            found.reject(f"the library record answered HTTP {answer.status}", url=notice_url)
            failures.failed(f"HTTP {answer.status} at {notice_url}")
            notices[notice_url] = None
        else:
            failures.ok()
            notices[notice_url] = library_record(_soup(answer), notice_url)
    record = notices[notice_url]
    if not record:
        return []
    if not record["files"]:
        found.reject(
            "the library record lists no file", url=notice_url, title=record["details"].get("library_title")
        )
    return [(url, {**record["details"], "library_file_label": label}) for url, label in record["files"]]


def library_record(soup, notice_url: str) -> dict:
    """What a library record (PMB notice) says: title, publisher and year, pages, language, its files."""
    text = clean(soup.get_text(" "))

    def field(name: str, after: str) -> str | None:
        m = re.search(rf"{name}\s*:\s*(.+?)\s+(?:{after})\s*:", text)
        return clean(m.group(1)) if m else None

    language = field("Langues", "Catégories|Tags|Index|Note|Résumé|Permalink")
    files = []
    for a in soup.find_all("a", href=True):
        what, url = link_kind(a["href"])
        if what == "file" and "doc_num.php" in url and url not in [f for f, _ in files]:
            files.append((url, clean(a.get_text(" ")) or clean(a.get("title"))))
    pages = re.search(r"Format\s*:\s*(\d+)\s*p\.", text)
    code = {"français": "fr", "anglais": "en", "espagnol": "es", "portugais": "pt", "english": "en"}
    return {
        "files": files,
        "details": {
            "library_record": notice_url,
            "library_title": field("Titre", "Auteurs?|Type de document|Editeur"),
            "library_publisher": field("Editeur", "Format|Note générale|Langues|Catégories"),
            "pages": int(pages.group(1)) if pages else None,
            "language": code.get((language or "").split()[0].lower()) if language else None,
            "language_from": f"the library record ({language})" if language else None,
        },
    }


def english_link(found, client, version: dict, link: dict, notices: dict, failures) -> None:
    """A file on an Act's English page: the French page's file again (kept beside it), an unofficial
    translation (listed without a file, until the owner decides on OHADA's other language versions), or
    a Drive link (never fetched)."""
    listed = {**act_listed(version, link), "page_language": "en"}
    kind = act_kind(version["title"] or version["page_title"])
    where = {"record_url": version["record_url"], "listing_url": version["listing_url"]}
    if link["what"] in ("drive", "sharepoint"):
        host = urlsplit(link["url"]).hostname
        found.no_file(
            kind,
            {**listed, "off_host_link": link["url"]},
            f"linked only on {host}, off OHADA's own hosts: never fetched",
            **where,
        )
        return
    if link["what"] == "file" and (
        TRANSLATION.search(file_name(link["url"])) or TRANSLATION.search(link["text"] or "")
    ):
        found.no_file(
            kind,
            {
                **listed,
                "file": link["url"],
                "file_name": file_name(link["url"]),
                "language": "en",
                "version": "unofficial English translation (its file's name)",
            },
            "an unofficial English translation: listed without a file until the owner decides on OHADA's other "
            "language versions",
            **where,
        )
        return
    files = (
        [(link["url"], {})]
        if link["what"] == "file"
        else notice_files(found, client, link["url"], notices, failures)
    )
    for url, record in files:
        if url in found.items:
            found.add(url, found.items[url]["type"], {**listed, **record}, record_url=version["record_url"])
            continue
        found.reject(
            "linked only from an English page, not from the French one: left for the owner's language decision",
            url=url,
            title=listed["title"],
            record_url=version["record_url"],
        )


# --- OHADA: the Journal officiel --------------------------------------------------------------------

JO_NAME = re.compile(r"^(?:jo|j\.o\.)[_.-]|journal[_-]officiel", re.I)
MEDIA_FIELDS = "id,date,modified,slug,title,source_url,mime_type,media_details,post"
JO_ISSUE = re.compile(r"\bN\s*°\s*(\d{1,3})\b|_n_(\d{1,3})\b|special_(\d{1,3})\b", re.I)


def jo_issue(text: str) -> int | None:
    m = JO_ISSUE.search(text or "")
    return int(next(g for g in m.groups() if g)) if m else None


def jo_details(title: str, name: str | None = None) -> dict:
    words = plain(f"{title} {name or ''}")
    special = bool(re.search(r"special|[_-]se[_-]", words))
    english = bool(re.search(r"anglaise|english|official[_-]translation", words))
    return {
        "issue": jo_issue(title) or jo_issue(name or ""),
        "special_edition": special or None,
        "edition_date": (fr_date(title) or fr_month(title)) if special else None,
        "language": "en" if english else "fr",
        "language_from": "the issue's title (an English compilation)" if english else OHADA_FRENCH,
    }


def read_ohada_jo(client, found, state: dict, log=print, budget=None) -> None:
    source = SOURCES["ohada-jo"]
    posts = wp_feed(client, source["url"])
    media = wp_feed(client, f"{source['media']}&_fields={MEDIA_FIELDS}")
    by_id = {post.get("id"): (post, url) for post, url in posts}
    files: dict[str, dict] = {}  # address -> what is known of the file
    linked_posts: set = set()
    for post, listing_url in posts:
        title = clean((post.get("title") or {}).get("rendered"))
        link = https(post.get("link") or "")
        why = on_path(link, OHADA_HOSTS, r"^/[a-z0-9%_-]+/?$") or sane_title(title)
        if why:
            found.reject(why, url=link, title=title)
            continue
        content = _soup_of((post.get("content") or {}).get("rendered"))
        for el in content.find_all(["a", "iframe", "embed"]):
            href = (el.get("href") or el.get("src") or "").strip()
            if not href:
                continue
            if SHAREPOINT.search(href):
                files.setdefault(
                    f"sharepoint:{post.get('id')}",
                    {"post": post, "sharepoint": href, "text": clean(el.get_text(" "))},
                )
                continue
            url = address(link, href)
            parts = urlsplit(url)
            if not parts.path.lower().endswith(".pdf"):
                continue
            if (parts.hostname or "").lower() not in OHADA_HOSTS:
                files.setdefault(f"old:{post.get('id')}", {"post": post, "old_link": url})
                continue
            entry = files.setdefault(url, {})
            entry.setdefault("post", post)
            entry.setdefault("listing_url", listing_url)
            linked_posts.add(post.get("id"))
    other = 0
    stems = {}
    for entry, listing_url in media:
        url = https(entry.get("source_url") or "")
        name = file_name(url)
        attached = by_id.get(entry.get("post"))
        if not (JO_NAME.search(name) or attached or url in files):
            other += 1
            stems.setdefault((url.rsplit("/", 1)[0], _stem_key(name)), []).append((entry, listing_url))
            continue
        held = files.setdefault(url, {})
        held["media"] = entry
        held.setdefault("listing_url", listing_url)
        if attached and "post" not in held:
            held["post"] = attached[0]
    # a file uploaded again under the same name beside a Journal officiel file, attached to no post
    kept_stems = {(u.rsplit("/", 1)[0], _stem_key(file_name(u))) for u in files if u.startswith("https://")}
    for key, entries in stems.items():
        if key in kept_stems:
            for entry, listing_url in entries:
                files[https(entry["source_url"])] = {"media": entry, "listing_url": listing_url}
                other -= 1
    by_issue = {}
    for post, _ in posts:
        title = clean((post.get("title") or {}).get("rendered"))
        if jo_issue(title) and not re.search(r"special|spécial", title, re.I):
            if jo_issue(title) not in by_issue or not post.get("slug", "").endswith("-pt"):
                by_issue[jo_issue(title)] = post
    kept = []
    for url, held in sorted(files.items()):
        if not url.startswith("https://"):
            continue
        kept.append(jo_item(found, client, url, held, by_issue, source))
    covered = {i["listed"].get("post_id") for i in kept} | {
        i["listed"].get("issue") for i in kept if not i["listed"].get("special_edition")
    }
    for key, held in sorted(files.items(), key=lambda kv: kv[0]):
        post = held.get("post")
        if key.startswith("sharepoint:") and post is not None:
            title = clean((post.get("title") or {}).get("rendered"))
            details = {
                "title": title,
                **jo_details(title, held.get("text")),
                "posted": (post.get("date") or "")[:10],
                "post_id": post.get("id"),
                "sharepoint_link": held["sharepoint"],
            }
            if post.get("id") in covered:
                continue  # the portal holds a file of the same post: the SharePoint link is beside it
            found.no_file(
                "gazette",
                details,
                "linked only on OHADA's SharePoint (ohada-my.sharepoint.com), off the portal: never fetched",
                record_url=https(post.get("link") or ""),
                listing_url=source["url"],
            )
            covered.add(post.get("id"))
    for post, listing_url in posts:
        title = clean((post.get("title") or {}).get("rendered"))
        issue = jo_issue(title)
        special = re.search(r"special|spécial", plain(title))
        if post.get("id") in covered or (issue and not special and issue in covered):
            continue
        found.no_file(
            "gazette",
            {
                "title": title,
                **jo_details(title),
                "posted": (post.get("date") or "")[:10],
                "post_id": post.get("id"),
            },
            "the post links or attaches no Journal officiel file",
            record_url=https(post.get("link") or ""),
            listing_url=listing_url,
        )
    for item in kept:  # the SharePoint link of a post whose file the portal holds
        sharepoint = files.get(f"sharepoint:{item['listed'].get('post_id')}")
        if sharepoint:
            item["listed"]["sharepoint_link"] = sharepoint["sharepoint"]
    reuploads = mark_reuploads(
        kept,
        key=lambda i: i["url"].rsplit("/", 1)[0] + "/" + (_stem_key(i["listed"].get("file_name")) or ""),
        order=lambda i: (copy_number(i["listed"].get("file_name")), i["listed"].get("uploaded") or "9999"),
    )
    share_details(kept)
    found.notes.append(f"{other} other PDFs in the media feed are not Journal officiel files: left out")
    found.cursor = {"posts": len(posts), "media": len(media), "files": len(kept), "reuploads": reuploads}


SHARED = (
    "title",
    "issue",
    "special_edition",
    "edition_date",
    "post_id",
    "posted",
    "language",
    "language_from",
)


def copy_number(name: str | None) -> int:
    """0 for a file's own name, n for the name WordPress gives its n-th upload again ('JO_n_04-2.pdf': 2)."""
    m = re.search(r"-(\d{1,2})\.(?:pdf|docx?)$", name or "", re.I)
    return int(m.group(1)) if m else 0


def share_details(kept: list[dict]) -> None:
    """A file uploaded again under the same name, attached to no post, takes the details of the upload of
    it a post names (its title, issue and post)."""
    groups: dict[str, list[dict]] = {}
    for item in kept:
        groups.setdefault(item["listed"].get("reupload_of") or item["url"], []).append(item)
    for members in groups.values():
        donor = next((i for i in members if i["listed"].get("post_id")), None)
        if donor is None:
            continue
        for item in members:
            if not item["listed"].get("post_id"):
                item["listed"].update(
                    {k: donor["listed"][k] for k in SHARED if donor["listed"].get(k) is not None}
                )
                item["listed"]["title_from"] = f"the post of the same file's other upload ({donor['url']})"
                item.setdefault("record_url", donor.get("record_url"))


def jo_item(found, client, url: str, held: dict, by_issue: dict, source: dict) -> dict:
    media = held.get("media") or {}
    name = file_name(url)
    special = re.search(r"special|[_-]se[_-]", name, re.I)
    post = held.get("post") or (None if special else by_issue.get(jo_issue(name)))
    post_title = clean((post.get("title") or {}).get("rendered")) if post else None
    media_title = clean((media.get("title") or {}).get("rendered"))
    title = (
        post_title or (media_title if len(media_title) > 3 and plain(media_title) != "ici" else None) or name
    )
    size = (media.get("media_details") or {}).get("filesize")
    stated = source["sizes"].get(url)
    details = {
        "title": title,
        "title_from": "the post"
        if post_title
        else "the media feed"
        if title == media_title
        else "the file's name",
        **jo_details(title, name),
        "file_name": name,
        "size_bytes": size or stated,
        "size_from": "the media feed"
        if size
        else "the survey's HEAD request of 2026-12-06"
        if stated
        else None,
        "year": year_in(title) or (int(media["date"][:4]) if media.get("date") and post is None else None),
        "posted": (post.get("date") or "")[:10] if post else None,
        "post_id": post.get("id") if post else None,
        "media_id": media.get("id"),
        "uploaded": (media.get("date") or "")[:10] or None,
        "old_link": None,
    }
    if details["issue"] is None:
        details["issue"] = jo_issue(name)
    return found.add(
        url,
        "gazette",
        details,
        raw={"media": media or None, "post": _post_raw(post) if post else None},
        listing_url=held.get("listing_url") or source["url"],
        record_url=https(post.get("link")) if post else None,
        refused=refusal(client, url, "robots.txt of www.ohada.org disallows this file"),
    )


# --- held: CCJA decisions --------------------------------------------------------------------------


def read_ccja(client, found, state: dict, log=print, budget=None) -> None:
    raise SourceStopped(f"held: {SOURCES['ccja-decisions']['held']}")


# --- BCEAO ---------------------------------------------------------------------------------------

BCEAO = "https://www.bceao.int"
BCEAO_HOSTS = {"www.bceao.int", "bceao.int"}
BCEAO_KINDS = (
    ("instruction", "instructions"),
    ("avis", "regulatory_notice"),
    ("decision", "order"),
    ("directive", "directive"),
    ("reglement", "regulation"),
    ("loi", "law"),
    ("statut", "charter"),
)


BCEAO_OTHER_KINDS = (("guide", "guideline"), ("recueil", "compilation"))


def bceao_kind(theme: str, title: str) -> tuple[str, str]:
    """(kind, from what): the listing's type word, or else the title's first word, or else a type its first
    words name ('Annexe à la Décision ...' as a decision's); 'other' when none names a known type."""
    for said, where in ((theme, "the listing's type"), (title, "the title")):
        first = plain(said).split()[:2]
        for word, kind in (*BCEAO_KINDS, *BCEAO_OTHER_KINDS):
            if first and first[0].startswith(word):
                return kind, where
    for word in re.findall(r"[a-z]+", plain(title))[:5]:
        for known, kind in BCEAO_KINDS:
            if word.startswith(known):
                return kind, "the title's first words"
    return "other", "neither the listing's type nor the title names a known type"


def read_bceao(client, found, state: dict, log=print, budget=None) -> None:
    base = SOURCES["bceao"]["url"]
    first = _soup(client.get(base))
    pages = [int(n) for a in first.find_all("a", href=True) for n in re.findall(r"[?&]page=(\d+)", a["href"])]
    last = max(pages, default=0)
    entries = bceao_entries(first, base)
    for page in range(1, last + 1):
        url = f"{base}?page={page}"
        entries += bceao_entries(_soup(client.get(url)), url)
    if not entries:
        raise SourceStopped(f"no regulatory text listed at {base}: the page changed")
    log(f"bceao: {len(entries)} entries over {last + 1} listing pages")
    failures = Failures()
    read = 0
    for entry in entries:
        path = urlsplit(entry["record_url"]).path
        if path.startswith("/sites/default/files/"):
            bceao_file_entry(found, client, entry)  # older entries link their file itself
            continue
        if path in ("", "/"):
            listed = bceao_listed(entry)
            found.no_file(
                listed.pop("kind"),
                listed,
                "the listing entry links nothing",
                listing_url=entry["listing_url"],
            )
            continue
        why = on_path(entry["record_url"], BCEAO_HOSTS, r"^/fr/reglementations/[a-z0-9%_-]+$") or sane_title(
            entry["title"]
        )
        if why:
            found.reject(why, url=entry["record_url"], title=entry["title"])
            continue
        answer = client.get(entry["record_url"])
        read += 1
        if answer.status != 200:
            found.reject(
                f"the record page answered HTTP {answer.status}",
                url=entry["record_url"],
                title=entry["title"],
            )
            failures.failed(f"HTTP {answer.status} at {entry['record_url']}")
            continue
        failures.ok()
        bceao_record(found, client, _soup(answer), entry)
    kept = bceao_institutional(found, client)
    found.cursor = {
        "entries": len(entries),
        "listing_pages": last + 1,
        "record_pages_read": read,
        "institutional_texts": kept,
    }


def bceao_institutional(found, client) -> int:
    """The Union's founding texts, which the Réglementations listing leaves out: the institutional page's
    files whose titles name one (its reports, bulletins and the staff ethics code are not law), then the
    seeded files no page lists (owner, 2026-12-08, banking and fintech survey)."""
    source = SOURCES["bceao"]
    page = source["institutional"]
    answer = client.get(page["url"])
    kept, seen = 0, set()
    links = _soup(answer).find_all("a", href=True) if answer.status == 200 else []
    if answer.status != 200:
        found.notes.append(f"the institutional page ({page['url']}) answered HTTP {answer.status}")
    for a in links:
        url = address(page["url"], a["href"].strip())
        title = clean(a.get_text(" "))
        if (
            url in seen
            or "/sites/default/files/" not in url
            or re.match(r"(?i)t[ée]l[ée]charger|consulter", title)
        ):
            continue
        kind = next((k for pattern, k in page["titles"] if re.search(pattern, title, re.I)), None)
        if kind is None:
            continue
        seen.add(url)
        why = (
            on_path(url, BCEAO_HOSTS, r"^/sites/default/files/")
            or document_or_reason(url)
            or sane_title(title)
        )
        if why:
            found.reject(why, url=url, title=title)
            continue
        found.add(
            url,
            kind,
            {
                "title": title,
                "year": year_in(file_name(url)) or year_in(title),
                "language": "fr",
                "language_from": FRENCH_SITE,
                "file_name": file_name(url),
                "linked_from": "the institutional page",
            },
            listing_url=page["url"],
            refused=refusal(client, url, "robots.txt of www.bceao.int disallows this file"),
        )
        kept += 1
    if links and not kept:
        found.notes.append(f"the institutional page ({page['url']}) lists none of the Union's founding texts")
    for seed in source.get("seeds", []):
        found.add(seed["url"], seed["type"], dict(seed["listed"]), listing_url=seed["found_by"])
        kept += 1
    return kept


def bceao_listed(entry: dict) -> dict:
    kind, kind_from = bceao_kind(entry["theme"], entry["title"])
    number = number_in(entry["title"])
    return {
        "title": entry["title"],
        "title_cut": "the listing cuts the title short" if entry["title"].endswith("…") else None,
        "instrument": entry["theme"] or None,
        "kind": kind,
        "kind_from": kind_from,
        "number": number,
        "enacting_body": organ_of(number, kind),
        "published": entry["published"],
        "year": int((entry["published"] or "0")[:4]) or year_in(entry["title"]),
        "language": "fr",
        "language_from": FRENCH_SITE,
    }


def bceao_file_entry(found, client, entry: dict) -> None:
    """A listing entry that links its file itself (no record page): the file, with what the listing says."""
    url = entry["record_url"]
    listed = bceao_listed(entry)
    kind = listed.pop("kind")
    why = (
        on_path(url, BCEAO_HOSTS, r"^/sites/default/files/")
        or document_or_reason(url)
        or sane_title(entry["title"])
    )
    if why:
        found.reject(why, url=url, title=entry["title"])
        return
    found.add(
        url,
        kind,
        {**listed, "file_name": file_name(url), "linked_from": "the listing (no record page)"},
        raw=entry["raw"],
        listing_url=entry["listing_url"],
        refused=refusal(client, url, "robots.txt of www.bceao.int disallows this file"),
    )


def bceao_entries(soup, listing_url: str) -> list[dict]:
    out = []
    for row in soup.select(".itemReg"):
        a = row.find("a", href=True)
        if a is None:
            continue
        theme = clean((row.select_one(".theme") or a).get_text(" "))
        title = clean((row.select_one(".desc") or a).get_text(" "))
        date = clean((row.select_one(".date") or row).get_text(" "))
        out.append(
            {
                "record_url": address(BCEAO, a["href"].strip()),
                "theme": theme,
                "title": title,
                "published": fr_date(date),
                "listing_url": listing_url,
                "raw": {"theme": theme, "title": title, "date": date, "href": a["href"].strip()},
            }
        )
    return out


def bceao_record(found, client, soup, entry: dict) -> None:
    view = soup.select_one(".cntActusWrp") or soup.select_one("article") or soup
    summary = re.sub(r"\s*Télécharger\s*$", "", clean((view.select_one(".desc") or view).get_text(" ")))[
        :1500
    ]
    heading = next((h for h in soup.find_all("h1") if clean(h.get_text(" ")) != "BCEAO NEWS"), None)
    full = clean(heading.get_text(" ")) if heading else ""
    if entry["title"].endswith("…") and full.startswith(entry["title"][:-1].rstrip()[:40]):
        entry = {**entry, "title": full, "listing_title": entry["title"]}
    time = view.find("time", datetime=True)
    kind, kind_from = bceao_kind(entry["theme"], entry["title"])
    number = number_in(entry["title"])
    taken = re.search(r"\b(?:a pris|a adopté|adopté|pris),?\s+le\s+(.{0,40})", summary, re.I)
    in_force = re.search(
        r"entr(?:e|era|ent)\s+en\s+vigueur\s+(?:le\s+|à compter du\s+)?(.{0,40})", summary, re.I
    )
    listed = {
        "title": entry["title"],
        "listing_title": entry.get("listing_title"),
        "title_from": "the record page (the listing cuts it short)" if entry.get("listing_title") else None,
        "title_cut": "the listing cuts the title short" if entry["title"].endswith("…") else None,
        "instrument": entry["theme"] or None,
        "kind_from": kind_from,
        "number": number,
        "enacting_body": organ_of(number, kind),
        "published": entry["published"],
        "date": (time["datetime"][:10] if time else None),
        "taken": fr_date(taken.group(1)) if taken else None,
        "in_force": fr_date(in_force.group(1)) if in_force else None,
        "year": int((entry["published"] or "0")[:4]) or year_in(entry["title"]),
        "summary": summary or None,
        "language": "fr",
        "language_from": FRENCH_SITE,
    }
    links = [a for a in view.select(".docLink a[href], .docDesc a[href]")]
    urls = list(dict.fromkeys(address(entry["record_url"], a["href"].strip()) for a in links))
    if not urls:
        found.no_file(
            kind,
            listed,
            "the record page links no file",
            record_url=entry["record_url"],
            listing_url=entry["listing_url"],
        )
        return
    for url in urls:
        why = on_path(url, BCEAO_HOSTS, r"^/sites/default/files/") or document_or_reason(url)
        if why:
            found.reject(why, url=url, title=entry["title"], record_url=entry["record_url"])
            continue
        found.add(
            url,
            kind,
            {**listed, "file_name": file_name(url)},
            raw=entry["raw"],
            listing_url=entry["listing_url"],
            record_url=entry["record_url"],
            refused=refusal(client, url, "robots.txt of www.bceao.int disallows this file"),
        )


# --- CIMA ------------------------------------------------------------------------------------------

CIMA_HOSTS = {"cima-afrique.org", "www.cima-afrique.org"}


def cima_kind(title: str, default: str) -> tuple[str | None, str | None]:
    """(kind, reason left out)."""
    words = plain(title)
    if re.match(r"r[eè]glement|reglement", words):
        return "regulation", None
    if words.startswith("circulaire"):
        return "circular", None
    if words.startswith(("decision", "communique", "avis", "interpretation")):
        return None, f"a {words.split()[0]} (decisions, communiqués and opinions wait for a later wave)"
    return default, None


def read_cima(client, found, state: dict, log=print, budget=None) -> None:
    pages = SOURCES["cima"]["pages"]
    failures = Failures()
    years_read = 0
    for page_name, default in (("regulations", "regulation"), ("crca", "regulation")):
        base = pages[page_name]
        soup = _soup(client.get(base))
        years = list(
            dict.fromkeys(
                address(base, a["href"])
                for a in soup.select("li.listMenuElement a[href]")
                if "?y=" in a["href"]
            )
        )
        if not years:
            raise SourceStopped(f"no year tabs at {base}: the page changed")
        for url in years:
            answer = client.get(url)
            if answer.status != 200:
                found.reject(f"the year page answered HTTP {answer.status}", url=url)
                failures.failed(f"HTTP {answer.status} at {url}")
                continue
            failures.ok()
            years_read += 1
            cima_year(found, client, _soup(answer), url, page_name, default)
    bulletins = cima_bulletins(found, client, _soup(client.get(pages["bulletins"])), pages["bulletins"])
    cima_code(found, client, _soup(client.get(pages["code"])), pages["code"])
    found.notes.append(
        "decisions of the CMA and the CRCA and the interpretations and opinions are left for a later wave"
    )
    found.cursor = {"year_pages": years_read, "bulletins": bulletins, "items": len(found.items)}


def cima_year(found, client, soup, url: str, page_name: str, default: str) -> None:
    heading = soup.select_one("#content h3") or soup.find("h3")
    heading_text = clean(heading.get_text(" ")) if heading else ""
    tab_year = year_in(heading_text)
    rows = soup.select("#content table tbody tr") or soup.select("table tbody tr")
    for tr in rows:
        cells = tr.find_all("td")
        if len(cells) < 2:
            continue
        signed, title = clean(cells[0].get_text(" ")), clean(cells[1].get_text(" "))
        what = {"title": title, "listing_url": url}
        why = sane_title(title)
        if why:
            found.reject(why, **what)
            continue
        kind, left_out = cima_kind(title, default)
        if left_out:
            found.reject(left_out, **what)
            continue
        listed = {
            "title": title,
            "number": number_in(title),
            "signed": fr_date(signed),
            "signed_text": signed or None,
            "year": int(fr_date(signed)[:4]) if fr_date(signed) else tab_year,
            "enacting_body": "Conseil des Ministres des Assurances (CMA)"
            if page_name == "regulations"
            else "Commission Régionale de Contrôle des Assurances (CRCA) or the Secrétariat Général",
            "year_tab": heading_text or None,
            "row_id": tr.get("id"),
            "language": "fr",
            "language_from": FRENCH_SITE,
        }
        links = [h for h in (a["href"].strip() for a in tr.find_all("a", href=True)) if h and h != "#"]
        links = [h for h in links if address(url, h).split("?")[0] != url.split("?")[0]]
        if not links:  # no link, or one to the listing page itself (an empty download link)
            found.no_file(kind, listed, "the row links no file", listing_url=url)
            continue
        for href in dict.fromkeys(links):
            cima_file(found, client, address(url, href), kind, listed, url)


def cima_file(
    found, client, url: str, kind: str, listed: dict, listing_url: str, record_url=None
) -> dict | None:
    why = on_path(url, CIMA_HOSTS, r"^/wp-content/uploads/") or document_or_reason(url)
    if why:
        found.reject(why, url=url, title=listed.get("title"), listing_url=listing_url)
        return None
    return found.add(
        url,
        kind,
        {**listed, "file_name": file_name(url)},
        listing_url=listing_url,
        record_url=record_url,
        refused=refusal(client, url, "robots.txt of cima-afrique.org disallows this file"),
    )


def cima_bulletins(found, client, soup, url: str) -> int:
    articles = soup.select("article")
    if not articles:
        raise SourceStopped(f"no bulletin listed at {url}: the page changed")
    count = 0
    for article in articles:
        heading = article.find(["h4", "h1", "h2", "h3"])
        title = clean(heading.get_text(" ")) if heading else ""
        link = article.find("a", href=True)
        size = article.select_one(".entry-docsx")
        edition = re.search(r"(\d+)\s*(?:e|er|ère|eme|ème)\b", title, re.I)
        listed = {
            "title": title,
            "edition": int(edition.group(1)) if edition else None,
            "size_stated": clean(size.get_text(" ")) if size else None,
            "size_bytes": size_in(size.get_text(" ")) if size else None,
            "size_from": "the page (as stated, 1 Ko = 1,024 bytes)" if size else None,
            "enacting_body": "CIMA",
            "language": "fr",
            "language_from": FRENCH_SITE,
        }
        if sane_title(title):
            found.reject(sane_title(title), title=title, listing_url=url)
            continue
        if link is None:
            found.no_file("gazette", listed, "the bulletin links no file", listing_url=url)
            continue
        if cima_file(found, client, address(url, link["href"]), "gazette", listed, url):
            count += 1
    return count


def cima_code(found, client, soup, url: str) -> None:
    title = (
        clean(soup.title.get_text(" ")) if soup.title else "Code des assurances des États membres de la CIMA"
    )
    links = [a for a in soup.find_all("a", href=True) if a["href"].lower().endswith(".pdf")]
    listed = {
        "title": title,
        "version": "2019 edition (the web edition's name, CODE CIMA 2019)",
        "year": 2019,
        "enacting_body": "CIMA",
        "web_edition": url,
        "language": "fr",
        "language_from": FRENCH_SITE,
    }
    if not links:
        found.no_file("code", listed, "the Code's web edition links no PDF", record_url=url, listing_url=url)
        return
    for a in links:
        text = clean(a.get_text(" "))
        cima_file(
            found,
            client,
            address(url, a["href"]),
            "code",
            {
                **listed,
                "link_text": text,
                "size_stated": text or None,
                "size_bytes": size_in(text),
                "size_from": "the link's words" if size_in(text) else None,
            },
            url,
            record_url=url,
        )


# --- OAPI ------------------------------------------------------------------------------------------

OAPI_HOSTS = {"oapi.int", "www.oapi.int"}
OAPI_LANGUAGES = (("fran", "fr"), ("angl", "en"), ("espag", "es"), ("portug", "pt"), ("arab", "ar"))
OAPI_WAVE_1 = ("fr", "en")


def read_oapi(client, found, state: dict, log=print, budget=None) -> None:
    url = SOURCES["oapi"]["url"]
    soup = _soup(client.get(url))
    text = clean(soup.get_text(" "))
    intro = re.search(r"Adopté en date du(.{0,400})", text)
    said = intro.group(0) if intro else ""
    adopted = fr_date(said)
    revisions = re.search(r"révision le\s+(.+?)\s+et le\s+(.+?)\.", said)
    annexes = []
    marker = soup.find(string=re.compile(r"\bannexes\b"))
    if marker is not None:
        for line in marker.find_all_next(string=True, limit=300):
            said = clean(line)
            if re.search(r"\(annexe\s+[IVX]+\)", said, re.I):
                annexes.append(said.rstrip(" ;,."))
            if plain(said).startswith("version") or len(annexes) >= 12:
                break
    base = {
        "title": "Accord de Bangui (révisé le 14 décembre 2015)"
        if revisions and "2015" in revisions.group(2)
        else "Accord de Bangui",
        "adopted": adopted,
        "revised": [fr_date(revisions.group(1)), fr_date(revisions.group(2))] if revisions else None,
        "year": int(fr_date(revisions.group(2))[:4]) if revisions and fr_date(revisions.group(2)) else None,
        "legal_effect": "sert de loi nationale pour chacun des Etats (the page)"
        if "loi nationale" in said
        else None,
        "annexes": annexes or None,
        "enacting_body": "OAPI",
    }
    versions = 0
    for a in soup.find_all("a", href=True):
        label = clean(a.get_text(" "))
        if not plain(label).startswith("version"):
            continue
        language = next((code for word, code in OAPI_LANGUAGES if word in plain(label)), None)
        file_url = https(address(url, a["href"]))
        listed = {
            **base,
            "version_label": label,
            "language": language,
            "language_from": f"the link's words ({label})",
        }
        why = on_path(file_url, OAPI_HOSTS, r"^/wp-content/uploads/") or document_or_reason(file_url)
        if why:
            found.reject(why, url=file_url, title=label)
            continue
        versions += 1
        if language not in OAPI_WAVE_1:
            found.no_file(
                "agreement",
                {**listed, "file": file_url, "file_name": file_name(file_url)},
                f"the {LANGUAGES.get(language, 'other')} version waits for the owner's decision on OAPI's other "
                "language versions (wave 2)",
                record_url=url,
                listing_url=url,
            )
            continue
        found.add(
            file_url,
            "agreement",
            {**listed, "file_name": file_name(file_url)},
            listing_url=url,
            record_url=url,
            refused=refusal(
                client, file_url, f"robots.txt of {urlsplit(file_url).hostname} disallows this file"
            ),
        )
    if not versions:
        raise SourceStopped(f"no language version linked at {url}: the page changed")
    found.cursor = {"versions": versions}


# --- UEMOA ---------------------------------------------------------------------------------------

EDOC_HOSTS = {"e-docucenter.uemoa.int"}
EDOC_KINDS = (
    (re.compile(r"\brecueil\b"), "compilation"),
    (re.compile(r"tarif exterieur commun"), "compilation"),
    (re.compile(r"\breglement\b"), "regulation"),
    (re.compile(r"legistique"), "guideline"),
)


def read_uemoa_edocucenter(client, found, state: dict, log=print, budget=None) -> None:
    url = SOURCES["uemoa-edocucenter"]["url"]
    pages = [url]
    seen_pages = {url}
    rows_read = 0
    while pages:
        page_url = pages.pop(0)
        soup = _soup(client.get(page_url))
        rows = soup.select("table.tbdownload tbody tr") or soup.select("table tbody tr")
        if not rows and page_url == url:
            raise SourceStopped(f"no download table at {url}: the page changed")
        for tr in rows:
            rows_read += 1
            edoc_row(found, client, tr, page_url)
        for a in soup.select("a[href*='page=']"):
            nxt = address(page_url, a["href"])
            if nxt not in seen_pages and urlsplit(nxt).path == urlsplit(url).path:
                seen_pages.add(nxt)
                pages.append(nxt)
    found.cursor = {"rows": rows_read, "pages": len(seen_pages)}


def edoc_row(found, client, tr, page_url: str) -> None:
    cells = tr.find_all("td")
    if len(cells) < 3:
        return
    title = clean(cells[1].get_text(" "))
    link = tr.find("a", href=True)
    words = plain(title)
    kind = next((k for pattern, k in EDOC_KINDS if pattern.search(words)), None)
    file_url = address(page_url, link["href"]) if link else None
    if sane_title(title):
        found.reject(sane_title(title), title=title, url=file_url)
        return
    if kind is None:
        found.reject(
            "a management document of the Commission (plan, guide, charter, strategy), not a legal text",
            title=title,
            url=file_url,
        )
        return
    listed = {
        "title": title,
        "row": clean(cells[0].get_text(" ")) or None,
        "enacting_body": "UEMOA",
        "year": year_in(title),
        "language": "fr",
        "language_from": FRENCH_SITE,
    }
    if not file_url:
        found.no_file(kind, listed, "the row links no file", listing_url=page_url)
        return
    why = on_path(file_url, EDOC_HOSTS, r"^/sites/default/files/") or document_or_reason(file_url)
    if why:
        found.reject(why, url=file_url, title=title)
        return
    found.add(
        file_url,
        kind,
        {
            **listed,
            "file_name": file_name(file_url),
            "uploaded": (re.search(r"/files/(\d{4}-\d\d)/", file_url) or [None, None])[1],
        },
        listing_url=page_url,
        refused=refusal(client, file_url, "robots.txt of e-docucenter.uemoa.int disallows this file"),
    )


def read_uemoa_commission(client, found, state: dict, log=print, budget=None) -> None:
    """www.uemoa.int's home page, asked for once: on 2026-12-06 its server left out its intermediate
    certificate, so TLS verification failed. A failure stops the source with its reason; verification is
    never turned off or worked around."""
    url = SOURCES["uemoa-commission"]["url"]
    try:
        answer = client.get(url)
    except polite.Disallowed as error:
        note = (client.robots_state().get("www.uemoa.int") or {}).get("note") or ""
        if "unreachable" in note:
            raise SourceStopped(
                f"www.uemoa.int could not be read ({note}); TLS verification is never turned off"
            ) from error
        raise
    raise SourceStopped(
        f"www.uemoa.int answered HTTP {answer.status}: the site can be read again, but no listing reader "
        "is written yet (the survey could not see its pages)"
    )


# --- Commission Bancaire de l'UMOA (wave 3) ----------------------------------------------------------

CB_HOSTS = {"www.cb-umoa.org"}
CB_KINDS = (
    ("lettre", "circular"),  # a letter-circular of the Secretariat General
    ("circulaire", "circular"),
    ("convention", "agreement"),
    ("traite", "treaty"),
    *BCEAO_KINDS,
    ("recueil", "compilation"),
    ("guide", "guideline"),
)
CB_NUMBER = re.compile(r"^[^\d]{0,40}?\b(\d[\w/.–-]*\d)\b")


def cb_kind(title: str) -> tuple[str, str]:
    """(kind, from what): the title's first word, or else the first instrument its first words name
    ('Annexe à la Convention ...' as the convention's); 'other' when none names a known type."""
    words = re.findall(r"[a-z]+", plain(title))
    for word, kind in CB_KINDS:
        if words and words[0].startswith(word):
            return kind, "the title"
    for said in words[:6]:
        for word, kind in CB_KINDS:
            if said == word if word == "loi" else said.startswith(word):
                return kind, "the title's first words"
    return "other", "the title names no known type"


def cb_number(title: str) -> str | None:
    """'Circulaire N° 012-2026/CB/CS ...' -> '012-2026/CB/CS', 'Circulaire 02-2020 ...' -> '02-2020',
    'Instruction n° 001 - 01 - 2020' -> '001-01-2020', 'Instruction n° 15 07 2025 RFE' -> '15-07-2025'."""
    title = re.sub(r"\s*[-–—]\s*(?=\d)", "-", title or "")
    title = re.sub(r"(?<=[°º] )(\d{1,3}) (\d\d) ((?:19|20)\d\d)\b", r"\1-\2-\3", title)
    title = re.sub(r"(?<=[°º])(\d{1,3}) (\d\d) ((?:19|20)\d\d)\b", r"\1-\2-\3", title)
    number = number_in(re.sub(r"(?i)\bn\s*'\s*(?=\d)", "n° ", title))  # "Circulaire n' 002-2026/CB/CS"
    if number:
        return number
    m = CB_NUMBER.match(title)
    return m.group(1) if m and re.search(r"[-/]", m.group(1)) else None


def cb_body(title: str, kind: str, number: str | None) -> str | None:
    words = plain(title)
    if words.startswith("lettre"):
        return "Secrétariat Général de la Commission Bancaire de l'UMOA"
    if kind == "circular":
        return "Commission Bancaire de l'UMOA"
    return organ_of(number, kind)


def read_cb_umoa(client, found, state: dict, log=print, budget=None) -> None:
    from .sources import CB_LEFT_OUT

    base = SOURCES["cb-umoa"]["url"]
    soup = _soup(client.get(base))
    body = soup.select_one("article") or soup
    sections: dict[str, str] = {}
    for a in body.find_all("a", href=True):
        url = address(base, a["href"].strip()).split("#")[0]
        parts = urlsplit(url)
        if (parts.hostname or "") in CB_HOSTS and parts.path.startswith("/fr/") and url != base:
            sections.setdefault(url, clean(a.get_text(" ")))
    if not sections:
        raise SourceStopped(f"no subject page linked at {base}: the page changed")
    log(f"cb-umoa: {len(sections)} subject pages")
    failures = Failures()
    pages_read = entries = 0
    for section_url, section in sections.items():
        slug = unquote(urlsplit(section_url).path).rstrip("/").rsplit("/", 1)[-1]
        if slug in CB_LEFT_OUT:
            found.notes.append(f"subject page '{section}' ({section_url}) not read: {CB_LEFT_OUT[slug]}")
            continue
        queue, seen = [section_url], {section_url}
        while queue:
            page_url = queue.pop(0)
            answer = client.get(page_url)
            pages_read += 1
            if answer.status != 200:
                found.complete = False
                found.notes.append(f"the subject page {page_url} answered HTTP {answer.status}")
                failures.failed(f"HTTP {answer.status} at {page_url}")
                continue
            failures.ok()
            page = _soup(answer)
            rows = page.select("li.view-list-item")
            if not rows and page_url == section_url:
                found.notes.append(f"the subject page '{section}' ({section_url}) lists no entry")
            for row in rows:
                entries += 1
                cb_entry(found, client, row, page_url, section)
            for a in page.select(".pager a[href]"):
                nxt = address(page_url, a["href"].strip())
                if parse_qs(urlsplit(nxt).query).get("page", ["0"]) == ["0"]:
                    continue  # the first page, read already
                if nxt not in seen and urlsplit(nxt).path == urlsplit(section_url).path:
                    seen.add(nxt)
                    queue.append(nxt)
    found.cursor = {"subject_pages": len(sections), "pages_read": pages_read, "entries": entries}


def cb_entry(found, client, row, page_url: str, section: str) -> None:
    heading = row.select_one(".post-title")
    title = clean(heading.get_text(" ")) if heading is not None else ""
    when = row.find("time")
    posted_text = clean(when.get_text(" ")) if when is not None else ""
    links = list(dict.fromkeys(address(page_url, a["href"].strip()) for a in row.select("a[href]")))
    kind, kind_from = cb_kind(title)
    number = cb_number(title)
    listed = {
        "title": title,
        "kind_from": kind_from,
        "number": number,
        "enacting_body": cb_body(title, kind, number),
        "posted": to_date(posted_text),
        "year": year_in(title),
        "section": section,
        "language": "fr",
        "language_from": FRENCH_SITE,
    }
    raw = {"title": title, "posted": posted_text, "links": links}
    why = sane_title(title)
    if why:
        found.reject(why, title=title, url=links[0] if links else None, listing_url=page_url)
        return
    if not links:
        found.no_file(kind, listed, "the entry links no file", listing_url=page_url)
        return
    for url in links:
        why = on_path(url, CB_HOSTS, r"^/sites/default/files/") or document_or_reason(url)
        if why:
            found.reject(why, url=url, title=title, listing_url=page_url)
            continue
        found.add(
            url,
            kind,
            {
                **listed,
                "file_name": file_name(url),
                "uploaded": (re.search(r"/files/(\d{4}-\d\d)/", url) or [None, None])[1],
            },
            raw=raw,
            listing_url=page_url,
            refused=refusal(client, url, "robots.txt of www.cb-umoa.org disallows this file"),
        )


# --- GABAC (wave 3) ------------------------------------------------------------------------------

GABAC_HOSTS = {"gabac.org", "www.gabac.org"}
GABAC_FIELDS = "id,date,modified,slug,title,source_url,media_details,post"
GABAC_KINDS = (
    (re.compile(r"^(?:r[eè]?glement|regulation|reglamento)\b"), "regulation"),
    (re.compile(r"^(?:directive|directiva)\b"), "directive"),
    (re.compile(r"^acte additionnel\b"), "treaty"),  # a CEMAC additional act completes the Treaty
    (re.compile(r"^(?:accord|agreement|acuerdo)\b"), "agreement"),
    (re.compile(r"^(?:decision|decisión)\b"), "order"),
    (re.compile(r"^loi\b"), "law"),
)
GABAC_LANGUAGES = (  # on the title as plain words; a trailing "en" or "es" is a version's mark
    (re.compile(r"\b(?:eng|english|anglais|ang)\b|\s(?:en)$|\bregulation\b|\bon (?:the|model)\b"), "en"),
    (re.compile(r"\b(?:esp|espagnol|espanol)\b|\s(?:es)$|\breglamento\b|\bdirectiva\b"), "es"),
)
GABAC_YEAR = re.compile(r"\bn\s*[°º.]*\s*0?\d{1,2}[\s_/-]+(\d\d)\b", re.I)


def gabac_words(title: str) -> str:
    """A media title as plain words: '12-Reglamento-n.°02_CEMAC' as 'reglamento n.°02 cemac'."""
    words = re.sub(r"[_-]+", " ", plain(title))
    return re.sub(r"^\s*\d{1,2}\s+", "", words).strip()


def gabac_kind(title: str) -> str | None:
    words = gabac_words(title)
    return next((kind for pattern, kind in GABAC_KINDS if pattern.search(words)), None)


def gabac_language(title: str) -> str:
    words = gabac_words(title)
    return next((lang for pattern, lang in GABAC_LANGUAGES if pattern.search(words)), "fr")


def gabac_year(title: str) -> int | None:
    """The year a title names, or a two-digit year after the number ('Règlement N°04 24 CEMAC' as 2024)."""
    year = year_in(title)
    if year:
        return year
    m = GABAC_YEAR.search(gabac_words(title))
    return 2000 + int(m.group(1)) if m else None


def read_gabac(client, found, state: dict, log=print, budget=None) -> None:
    base = f"{SOURCES['gabac']['url']}&_fields={GABAC_FIELDS}"
    media = wp_feed(client, base)
    if not media:
        raise SourceStopped(f"no file in the media feed at {base}: the feed changed")
    log(f"gabac: {len(media)} PDFs in the media feed")
    kept = []
    for entry, listing_url in media:
        title = clean((entry.get("title") or {}).get("rendered"))
        url = address(listing_url, (entry.get("source_url") or "").strip())
        raw = {k: entry.get(k) for k in ("id", "date", "modified", "slug", "title", "source_url", "post")}
        raw["filesize"] = (entry.get("media_details") or {}).get("filesize")
        why = sane_title(title)
        if why:
            found.reject(why, title=title, url=url)
            continue
        kind = gabac_kind(title)
        if kind is None:
            found.reject(
                "not a legal text by its title (a report, mutual evaluation, speech, notice, terms of "
                "reference, brochure or resolution)",
                title=title,
                url=url,
            )
            continue
        language = gabac_language(title)
        listed = {
            "title": title,
            "number": number_in(re.sub(r"(\d)([A-Za-z])", r"\1 \2", title.replace("_", " "))),
            "year": gabac_year(title),
            "uploaded": (entry.get("date") or "")[:10] or None,
            "size_bytes": raw["filesize"],
            "language": language,
            "language_from": "the title" if language != "fr" else "the title names no other language",
            "file_name": file_name(url),
        }
        if language not in ("fr", "en"):
            found.no_file(
                kind,
                listed,
                f"a {LANGUAGES[language]} version: listed without a file until the owner decides on other "
                "language versions",
                listing_url=listing_url,
                url=url,
            )
            continue
        why = on_path(url, GABAC_HOSTS, r"^/wp-content/uploads/") or document_or_reason(url)
        if why:
            found.reject(why, title=title, url=url)
            continue
        kept.append(
            found.add(
                url,
                kind,
                listed,
                raw=raw,
                listing_url=listing_url,
                refused=refusal(client, url, "robots.txt of gabac.org disallows this file"),
            )
        )
    marked = mark_reuploads(
        kept,
        key=lambda i: _stem_key(i["listed"].get("file_name")),
        order=lambda i: i["listed"].get("uploaded") or "",
    )
    found.cursor = {"media": len(media), "kept": len(kept), "reuploads": marked}


READERS = {
    "ohada-treaties": read_ohada_treaties,
    "ohada-uniform-acts": read_ohada_uniform_acts,
    "ohada-jo": read_ohada_jo,
    "ccja-decisions": read_ccja,
    "bceao": read_bceao,
    "cima": read_cima,
    "oapi": read_oapi,
    "uemoa-edocucenter": read_uemoa_edocucenter,
    "uemoa-commission": read_uemoa_commission,
    "cb-umoa": read_cb_umoa,
    "gabac": read_gabac,
}
