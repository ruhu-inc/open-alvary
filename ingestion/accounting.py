"""Where every printed line of a source went (owner, 2026-10-29: account for every line).

A preparer turns a source file into review documents. This module says, for one file, where each
of its printed lines and words ended up: in a document's text, set apart as page furniture (running
headers, page numbers) or left out deliberately with a record (a court portal's summary card, a law
report's headnotes), or nowhere at all, with the reason. Nothing here changes what a preparer writes:
the audit run (ingestion.prepare_job, PREPARE_MODE=audit) prepares each file into an AuditCollection,
which writes no document and keeps these reports instead, so that what is lost can be measured
before anything is fixed.

The reasons a line can reach no document:

  (notice                      not a loss: a Gazette notice, not legislation, recorded as such; owner,
                              2026-10-29)
  no_language                 Rwanda: a column whose language was not recognised (a cover page whose
                              title lines span the page, an issue's front page): it is in no language's
                              text
  before_first_instrument     printed before the first instrument the reader recognised (an issue's
                              masthead and contents, a cover page); for a file the Layout Parser read, before
                              its first document, and so on for the two after
  between_instruments         between two recognised instruments, in no one's range
  after_last_instrument       after the last instrument's range
  language_without_version    a language printed in the file for which no version was made
  no_instrument_found         the file gave no instrument at all
  annex_without_instrument    Rwanda: an annex whose instrument was not found
  lost_in_layout              Rwanda: a page with printed words that came out of the layout with none in any
                              column (lost_pages), so no later step could see it; a file the Layout Parser
                              read (cloud_file): a page in a document that the Layout Parser read as empty
                              where the OCR found words
  not_in_any_document         Nigeria's PDFs: a page no instrument's pages include
  front_page                  the same, for page 1 (a Gazette's masthead and contents)
  dropped_within_page         words of a page that is in a document but did not reach it
  inside_judgment_column      a court page: words in the judgment's column that reach neither the
                              reading nor any record of what was left out
"""

import json
import re
from collections import Counter

WORD = re.compile(r"[^\W_]+")
PRINTED = re.compile(r"[^\W\d_]{2}")  # a word, not a figure or a speck: two letters running
SAMPLES_PER_REASON = 3
SAMPLE_CHARS = 160


def words(text: str) -> list[str]:
    return WORD.findall((text or "").casefold())


def texts(value) -> list[str]:
    """Every printed string inside a line, node, table or record: a dict's "text", a list's items."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        out = list(texts(value.get("text"))) if isinstance(value.get("text"), str) else []
        for key in ("table", "header_rows", "body_rows", "rows", "cells", "children"):
            if key in value:
                out += texts(value[key])
        return out
    if isinstance(value, (list, tuple)):
        return [t for item in value for t in texts(item)]
    return []


def count(value) -> int:
    return sum(len(words(t)) for t in texts(value))


class Ledger:
    """One file's account: lines and words by where they went, the reasons for those that went
    nowhere, the pages concerned and a few of the lines themselves as evidence."""

    def __init__(self, pages: int):
        self.pages = pages
        self.lines = Counter()
        self.words = Counter()
        self.unplaced: dict[str, dict] = {}
        self.placed_pages: set[int] = set()
        self.content_pages: set[int] = set()
        # Each page's words that went nowhere, by reason, and the first of them printed there.
        self.page_unplaced: dict[int, Counter] = {}
        self.page_sample: dict[int, str] = {}

    def add(self, where: str, line, page: int | None, reason: str | None = None) -> None:
        n = count(line)
        self.lines[where] += 1
        self.words[where] += n
        if page is not None and n and where != "furniture":
            self.content_pages.add(page)
            if where in ("document", "annex"):
                self.placed_pages.add(page)
        if where == "unplaced":
            entry = self.unplaced.setdefault(reason, {"lines": 0, "words": 0, "pages": set(), "samples": []})
            entry["lines"] += 1
            entry["words"] += n
            if page is not None:
                entry["pages"].add(page)
            text = " ".join(texts(line)).strip()
            self._on_page(page, reason, n, text)
            if text and len(entry["samples"]) < SAMPLES_PER_REASON:
                entry["samples"].append({"page": page, "text": text[:SAMPLE_CHARS]})

    def add_words(self, where: str, n: int, page: int | None = None, reason: str | None = None, sample=None):
        """Words counted without lines (a court page's words, a page's words lost inside it)."""
        if not n:
            return
        self.words[where] += n
        if where == "unplaced":
            entry = self.unplaced.setdefault(reason, {"lines": 0, "words": 0, "pages": set(), "samples": []})
            entry["words"] += n
            if page is not None:
                entry["pages"].add(page)
            self._on_page(page, reason, n, sample)
            if sample and len(entry["samples"]) < SAMPLES_PER_REASON:
                entry["samples"].append({"page": page, "text": sample[:SAMPLE_CHARS]})

    def _on_page(self, page: int | None, reason: str | None, n: int, text: str | None) -> None:
        if page is None or not n:
            return
        self.page_unplaced.setdefault(page, Counter())[reason] += n
        if text:
            self.page_sample.setdefault(page, text[:SAMPLE_CHARS])

    def left_out(self) -> list[dict]:
        """The pages none of whose words reached a document or an annex, each with its words that went
        nowhere, the reason most of them did, and the first of them. A page that is all the Gazette's
        notices is recorded as such, not here."""
        return [
            {
                "page": page,
                "reason": reasons.most_common(1)[0][0],
                "words": sum(reasons.values()),
                "text": self.page_sample.get(page, ""),
            }
            for page, reasons in sorted(self.page_unplaced.items())
            if page not in self.placed_pages
        ]

    def report(self, **more) -> dict:
        unplaced_pages = sorted(self.content_pages - self.placed_pages)
        return {
            "pages": self.pages,
            "lines": dict(self.lines),
            "words": dict(self.words),
            "unplaced": {
                reason: {**entry, "pages": sorted(entry["pages"])}
                for reason, entry in sorted(self.unplaced.items())
            },
            # Pages with printed words of which none reached a document or an annex.
            "pages_unplaced": unplaced_pages,
            "first_page_unplaced": 1 in unplaced_pages,
            **more,
        }


# --- Rwanda: the Gazette's and the RLRC's PDFs (ingestion.rwanda, ingestion.rw_gazette) ---------------


def lost_pages(pages: list[dict], split: list[dict]) -> dict[int, int]:
    """The pages the layout lost, each with its printed words: `pages` as read from the file (pdftotext's
    words, or our OCR's), `split` the same pages in columns (rw_gazette.split_issue, correct_page). A page is
    lost when words are printed on it outside its running headers and no column holds any. Found from the
    two ends, whatever the reason, because a page without columns looks like a blank one to every later
    step: before 2026-12-17 some 600 such pages of 84 files were in no document and in no report. A page of
    figures and marks alone (its own number, specks read as letters) has no words to lose."""
    lost = {}
    for page, columns in zip(pages, split, strict=True):
        if any(PRINTED.search(text) for text in texts(page["words"])) and not count(
            [column["lines"] for column in columns["columns"]]
        ):
            left = count(page["words"]) - count(columns.get("furniture", []))
            if left > 0:
                lost[columns["page"]] = left
    return lost


def rwanda_issue(
    split: list[dict],
    roles: dict[int, int],
    found: list[dict],
    written_annexes: set[int],
    page_count: int,
    languages: tuple[str, ...] = ("rw", "en", "fr"),
    notices: list[dict] | None = None,
    front_pages: set[int] | frozenset = frozenset(),
    lost: dict[int, int] | None = None,
    annex_languages: dict[int, set[str]] | None = None,
) -> dict:
    """One Rwandan file's account. `split` is its pages as rw_gazette.split_issue gives them (columns
    with their language and lines, furniture apart), `roles` its annex pages (rw_gazette.annex_pages),
    `found` its instruments with each language version's range in that language's stream
    (rw_gazette.streams, which leaves annex pages out), `written_annexes` the annexes that became
    documents (those whose instrument was found), `lost` the pages the layout lost (lost_pages),
    `annex_languages` the languages each annex was written in (a column of it in another reached nothing)."""
    ledger = Ledger(page_count)
    # Each language's stream, position by position, as rw_gazette.streams builds it.
    position: dict[str, list[tuple[int, int, int]]] = {language: [] for language in languages}
    for page in split:
        if page["page"] in roles or page["page"] in front_pages:
            continue
        for c, column in enumerate(page["columns"]):
            if column["language"] in position:
                position[column["language"]] += [(page["page"], c, i) for i in range(len(column["lines"]))]
    placed: set[tuple[int, int, int]] = set()
    ranges: dict[str, list[tuple[int, int]]] = {language: [] for language in languages}
    for entry in found:
        for language, version in entry["versions"].items():
            if language not in position:
                continue
            ranges[language].append((version["start"], version["end"]))
            placed.update(position[language][version["start"] : version["end"]])
    index = {key: (language, k) for language, keys in position.items() for k, key in enumerate(keys)}
    # Lines in a notice (rw_gazette.notices): recorded as the Gazette's notices, not legislation.
    noticed: set[tuple[int, int, int]] = set()
    for notice in notices or []:
        noticed.update(position.get(notice["language"], [])[notice["start"] : notice["end"]])
    any_version = any(ranges.values())

    def why(key: tuple[int, int, int], column: dict) -> str:
        if column["language"] not in position:
            return "no_language"
        if not any_version:
            return "no_instrument_found"
        language, k = index[key]
        spans = ranges[language]
        if not spans:
            return "language_without_version"
        if k < min(start for start, _ in spans):
            return "before_first_instrument"
        if k >= max(end for _, end in spans):
            return "after_last_instrument"
        return "between_instruments"

    for page in split:
        number = page["page"]
        for line in page.get("furniture", []):
            ledger.add("furniture", line, number)
        for c, column in enumerate(page["columns"]):
            for i, line in enumerate(column["lines"]):
                key = (number, c, i)
                if number in front_pages:  # a Gazette issue's front page: its own front matter, recorded
                    ledger.add("notice", line, number)
                elif number in roles:
                    written = (annex_languages or {}).get(roles[number])
                    if written is not None and (column["language"] or "en") not in written:
                        ledger.add("unplaced", line, number, "language_without_version")
                    elif roles[number] in written_annexes:
                        ledger.add("annex", line, number)
                    else:
                        ledger.add("unplaced", line, number, "annex_without_instrument")
                elif key in placed:
                    ledger.add("document", line, number)
                elif key in noticed:
                    ledger.add("notice", line, number)
                else:
                    ledger.add("unplaced", line, number, why(key, column))
    for number, n in (lost or {}).items():
        ledger.content_pages.add(number)  # unseen by the lines above: no column holds any of it
        ledger.add_words("unplaced", n, number, "lost_in_layout")
    without_words = [
        p["page"]
        for p in split
        if not p.get("furniture")
        and not any(c["lines"] for c in p["columns"])
        and p["page"] not in (lost or {})
    ]
    starts = [
        version["pages"][0]
        for entry in found
        for version in entry["versions"].values()
        if version.get("pages")
    ]
    return ledger.report(
        pages_left_out=ledger.left_out(),
        pages_without_words=without_words,
        instruments=len(found),
        first_document_page=min(starts) if starts else None,
        title_from_listing=any(entry.get("title_from_listing") for entry in found),
    )


# --- Nigeria: PDFs read by the Layout Parser (ingestion.ng_documents) ----------------------------------


def _node_where(node: dict) -> str:
    return "furniture" if node.get("kind") == "furniture" else "document"


def ng_pdf(reading: dict, parts: list[dict], ocr_check_error: str | None = None) -> dict:
    """One Nigerian PDF's account: `reading` the file's whole reading (ng_documents.cloud_reading),
    `parts` the readings of the documents made from it (ng_documents.documents)."""
    pages = reading.get("pages", [])
    ledger = Ledger(reading.get("summary", {}).get("pages") or len(pages))
    in_parts: dict[int, dict] = {}
    for part in parts:
        for page in part.get("pages", []):
            kept = in_parts.get(page["page"])
            # A page shared by two documents (an issue's page holding the end of one and the start of
            # the next) counts once, by the fuller of its two copies.
            if kept is None or count(page.get("nodes", [])) > count(kept.get("nodes", [])):
                in_parts[page["page"]] = page
    for page in pages:
        number = page["page"]
        if number in in_parts:
            part_page = in_parts[number]
            for node in part_page.get("nodes", []):
                ledger.add(_node_where(node), node, number)
            lost = sum(count(n) for n in page.get("nodes", []) if _node_where(n) == "document") - sum(
                count(n) for n in part_page.get("nodes", []) if _node_where(n) == "document"
            )
            if lost > 0:
                ledger.add_words("unplaced", lost, number, "dropped_within_page")
            continue
        reason = (
            "front_page"
            if number == 1 and parts
            else "not_in_any_document"
            if parts
            else "no_instrument_found"
        )
        for node in page.get("nodes", []):
            if node.get("kind") == "furniture":
                ledger.add("furniture", node, number)
            else:
                ledger.add("unplaced", node, number, reason)
    return ledger.report(
        documents=len(parts),
        **({"ocr_check_error": ocr_check_error} if ocr_check_error else {}),
    )


# --- Nigeria: the National Industrial Court's record pages (ingestion.nicn) ----------------------------

INVISIBLE = ("script", "style", "noscript", "template", "head")
JUDGMENT_COLUMN = "div.light-background div.col-12"
# Elements that break a line where a browser shows them; any other element runs on in its line, so
# "28<sup>th</sup>" reads "28th", as the reader gives it, and not "28 th".
BLOCKS = (
    "p, div, br, li, ul, ol, table, tr, td, th, h1, h2, h3, h4, h5, h6, blockquote, section, article, "
    "header, footer, pre, hr, dd, dt, dl"
)
TOKEN = re.compile(r"\d+|[^\W\d_]+")


def tokens(text: str) -> list[str]:
    """A court page's words for comparison: runs of figures and runs of letters apart ("28th" is 28 and
    th either way), so a figure set apart from its letters on the page still matches the reading."""
    # The reader writes the naira the page strikes through ("N̶298") as its sign ("₦298"): one word.
    return TOKEN.findall((text or "").replace("₦", " n ").casefold())


def visible_text(element) -> str:
    """An element's text as a browser lays it out: lines broken at block elements only."""
    for block in element.select(BLOCKS):
        block.insert_before(" ")
        block.insert_after(" ")
    return element.get_text("")


def _unplaced_run(printed: list[str], left: Counter) -> tuple[int, str | None]:
    """How many of the `printed` words (in printed order) the placed words do not account for, and the
    first run of them, with the words before and after it, as evidence."""
    missing, run, sample, before, context = 0, [], None, [], []
    for token in printed:
        if left[token] > 0:
            left[token] -= 1
            if run and sample is None:
                sample = " ".join([*context, "[" + " ".join(run) + "]", token])
            run = []
            before = (before + [token])[-3:]
        else:
            if not run:
                context = before
            missing += 1
            run.append(token)
    if sample is None and run:
        sample = " ".join([*context, "[" + " ".join(run) + "]"])
    return missing, sample


def nicn_page(raw: bytes, judgment) -> dict:
    """One court record page's account, by its words (a web page has no lines): those in the
    judgment's column against those in the reading, the furniture, the portal's summary card and a
    law report's headnotes kept beside it; and, apart, the portal's own words outside that column."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(raw.decode("utf-8", "replace"), "html.parser")
    for element in soup.select(",".join(INVISIBLE)):
        element.decompose()
    everything = tokens(visible_text(soup))
    column = soup.select_one(JUDGMENT_COLUMN) or soup.body or soup
    inside_text = column.get_text("")
    if (
        getattr(judgment, "markup_as_text", False)
        or len(re.findall(r"</?(?:p|span|div)\b", inside_text)) >= 5
    ):
        # The portal printed the judgment's markup as text: its words are those of the text parsed again.
        inside_text = visible_text(BeautifulSoup(inside_text, "html.parser"))
    inside = tokens(inside_text)
    outside = sum((Counter(everything) - Counter(inside)).values())
    ledger = Ledger(1)
    document = [
        t
        for unit in judgment.units
        for t in tokens(
            " ".join(filter(None, [unit.marker or ""] + texts(unit.text) + texts(unit.rows or [])))
        )
    ]
    furniture = [t for item in judgment.furniture for t in tokens(" ".join(texts(item)))]
    set_aside = [
        t
        for item in [judgment.summary or "", *(judgment.editorial or [])]
        for t in tokens(" ".join(texts(item)))
    ]
    left = Counter(document) + Counter(furniture) + Counter(set_aside)
    missing, sample = _unplaced_run(inside, left)
    ledger.add_words("document", len(document), 1)
    ledger.add_words("furniture", len(furniture), 1)
    ledger.add_words("set_aside", len(set_aside), 1)
    ledger.add_words("unplaced", missing, 1, "inside_judgment_column", sample)
    held = (
        "partial"
        if judgment.partial
        else "empty"
        if judgment.empty
        else "text_held"
        if judgment.text_held
        else None
    )
    return ledger.report(
        words_in_column=len(inside),
        portal_words_outside_column=outside,
        **({"held": held} if held else {}),
    )


# --- every file the Layout Parser read (ng_documents, countries.gh.documents, countries.one_file) -------


def _furniture_words(page: dict) -> int:
    return count(page.get("furniture") or []) + count(
        [n for n in page.get("nodes") or [] if n.get("kind") == "furniture"]
    )


def _placed_text(page: dict) -> str:
    """The words a page gives its document: its nodes' (tables' cells included), running headers apart, as
    the workbench makes a page's units of them (workbench.content.read_units). Not the page's "text": that
    keeps only the nodes naming the page as theirs, and a file read 50 pages at a time (cloud_read) names
    the pages after its first 50 by their place in their group, so their "text" is empty."""
    return " ".join(t for n in page.get("nodes") or [] if n.get("kind") != "furniture" for t in texts(n))


def _printed(page: dict) -> tuple[int, str]:
    """A page's printed words outside its running headers, and the first of them: the most any reading
    of it saw (the Layout Parser's nodes, or the OCR's that checks it), so that a page the Layout Parser
    read as empty still counts the words the OCR found on it. A page of figures and marks alone has none."""
    own = _placed_text(page)
    best, sample = (count(own), own) if PRINTED.search(own) else (0, "")
    furniture = _furniture_words(page)
    for text in (page.get("checks") or {}).values():
        if isinstance(text, str) and PRINTED.search(text) and count(text) - furniture > best:
            best, sample = count(text) - furniture, text
    return best, " ".join(sample.split())[:SAMPLE_CHARS]


def cloud_file(reading: dict, parts: list[dict], held: set[int] | frozenset = frozenset()) -> dict:
    """The pages of one file the Layout Parser read that are in no document: `reading` the file's whole
    reading (ng_documents.cloud_reading, pages the Layout Parser lacked filled from the OCR), `parts` the
    readings of the documents written from it, `held` the pages set apart with a reason of their own (an
    issue's front page, the rest of an issue its cuts leave, a volume's Bills). A page with printed words
    is left out when no document holds it (before the first, between two, after the last) or when a
    document holds it but none of its words: the Layout Parser read the page as empty where the OCR found
    words (lost_in_layout). Before 2026-12-18 neither was reported for these files: the cover, contents and
    last page of OHADA's 2016 special edition in English reached no document and no record.
    Returns {"pages_left_out": [{"page", "reason", "words", "text"}], "lost": {page: words}}."""
    in_document: dict[int, dict] = {}
    for part in parts:
        for page in part.get("pages") or []:
            kept = in_document.get(page["page"])
            if kept is None or count(_placed_text(page)) > count(_placed_text(kept)):
                in_document[page["page"]] = page
    placed = sorted(in_document)
    left_out, lost = [], {}
    for page in reading.get("pages") or []:
        number = page["page"]
        words, text = _printed(page)
        if not words:
            continue
        if number in in_document:
            if PRINTED.search(_placed_text(in_document[number])):
                continue
            reason = "lost_in_layout"
            lost[number] = words
        elif number in held:
            continue
        elif not placed:
            reason = "no_instrument_found"
        elif number < placed[0]:
            reason = "before_first_instrument"
        elif number > placed[-1]:
            reason = "after_last_instrument"
        else:
            reason = "between_instruments"
        left_out.append({"page": number, "reason": reason, "words": words, "text": text})
    return {"pages_left_out": left_out, "lost": lost}


def flag_lost_cloud_pages(part: dict, lost: dict[int, int]) -> None:
    """Tells the reviewer of a document which of its pages the Layout Parser read as empty where the OCR
    found words (cloud_file's `lost`): a high flag on the page, with the OCR's words, and the document's
    counts redone. The flag's kind is Rwanda's (rw_gazette.flag_lost_pages)."""
    changed = False
    for page in part.get("pages") or []:
        if page["page"] not in lost:
            continue
        page.setdefault("flags", []).append(
            {
                "severity": "high",
                "kind": "page_lost",
                "primary": f"Page {page['page']}: {lost[page['page']]} printed words are in no document",
                "checks": dict(page.get("checks") or {}),
                "tokens": [0, 0],
                "readers_disagreeing": [],
            }
        )
        changed = True
    if changed and isinstance(part.get("summary"), dict):
        counts = {"high": 0, "medium": 0, "low": 0}
        for page in part["pages"]:
            for flag in page.get("flags") or []:
                counts[flag["severity"]] = counts.get(flag["severity"], 0) + 1
        part["summary"]["flags"] = counts


def held_pages(entries: list[dict] | None) -> set[int]:
    """The pages a file's held entries (and a volume's runs left out) set apart, each with its reason:
    "pages" as [first, last], or "pages_held" as the pages themselves."""
    out: set[int] = set()
    for entry in entries or []:
        pages = entry.get("pages")
        if isinstance(pages, list) and len(pages) == 2 and all(isinstance(p, int) for p in pages):
            out.update(range(pages[0], pages[1] + 1))
        out.update(p for p in entry.get("pages_held") or [] if isinstance(p, int))
    return out


def by_reason(pages_left_out: list[dict]) -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    for page in pages_left_out:
        out.setdefault(page["reason"], []).append(page["page"])
    return out


def manifest_left_out(indexes) -> dict[str, dict[str, list[int]]]:
    """Every page in no document, by reason and file, from the files' indexes ((name, index) pairs): the
    manifest's "left_out", as Rwanda's (rwanda.BucketCollection.save_manifest)."""
    out: dict[str, dict[str, list[int]]] = {}
    for name, index in indexes:
        if not isinstance(index, dict):
            continue
        sha = name.rsplit("/", 1)[-1].removesuffix(".json")
        for page in index.get("left_out") or []:
            out.setdefault(page["reason"], {}).setdefault(sha, []).append(page["page"])
    return out


# --- across files --------------------------------------------------------------------------------------


def summarise(reports: list[dict]) -> dict:
    """Many files' accounts as one: totals, each reason's files, words, lines and pages, and the files
    that lose the most."""
    totals_words, totals_lines = Counter(), Counter()
    reasons: dict[str, dict] = {}
    first_page, any_unplaced = 0, 0
    by_source: dict[str, Counter] = {}
    for report in reports:
        totals_words.update(report.get("words", {}))
        totals_lines.update(report.get("lines", {}))
        if report.get("first_page_unplaced"):
            first_page += 1
        if report.get("unplaced"):
            any_unplaced += 1
        source = by_source.setdefault(report.get("source") or "?", Counter())
        source["files"] += 1
        source["words"] += sum(report.get("words", {}).values())
        source["unplaced_words"] += report.get("words", {}).get("unplaced", 0)
        source["files_with_unplaced"] += bool(report.get("unplaced"))
        source["first_page_unplaced"] += bool(report.get("first_page_unplaced"))
        for reason, entry in report.get("unplaced", {}).items():
            total = reasons.setdefault(
                reason, {"files": 0, "lines": 0, "words": 0, "pages": 0, "examples": []}
            )
            total["files"] += 1
            total["lines"] += entry.get("lines", 0)
            total["words"] += entry["words"]
            total["pages"] += len(entry.get("pages", []))
            if len(total["examples"]) < 5 and entry.get("samples"):
                total["examples"].append(
                    {"file": report.get("name") or report.get("sha"), **entry["samples"][0]}
                )
    worst = sorted(reports, key=lambda r: r.get("words", {}).get("unplaced", 0), reverse=True)[:20]
    all_words = sum(totals_words.values())
    return {
        "files": len(reports),
        "files_with_unplaced": any_unplaced,
        "files_whose_first_page_is_unplaced": first_page,
        "words": dict(totals_words),
        "lines": dict(totals_lines),
        "unplaced_share": round(totals_words.get("unplaced", 0) / all_words, 4) if all_words else 0.0,
        "reasons": dict(sorted(reasons.items(), key=lambda kv: -kv[1]["words"])),
        "by_source": {k: dict(v) for k, v in sorted(by_source.items())},
        "worst": [
            {
                "file": r.get("name") or r.get("sha"),
                "url": r.get("url"),
                "unplaced_words": r.get("words", {}).get("unplaced", 0),
                "reasons": sorted(r.get("unplaced", {})),
            }
            for r in worst
            if r.get("words", {}).get("unplaced")
        ],
    }


def main(argv: list[str] | None = None) -> int:
    """python -m ingestion.accounting summary <folder>: the summary of an audit run's task reports,
    downloaded from work/<country>/audit/lines/<run>/."""
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(prog="python -m ingestion.accounting")
    sub = parser.add_subparsers(dest="action", required=True)
    summary = sub.add_parser("summary")
    summary.add_argument("folder", type=Path)
    args = parser.parse_args(argv)
    reports, failed, unreported = [], [], []
    for path in sorted(args.folder.glob("task-*.json")):
        task = json.loads(path.read_text())
        reports += task.get("reports", [])
        failed += task.get("failed", [])
        unreported += task.get("not_reported", [])
    out = summarise(reports)
    out["failed"] = len(failed)
    out["not_reported"] = len(unreported)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
