"""Official texts a source publishes as a web page or a Word file, as readings for review.

Most stored files are PDFs, read by the cloud's readers. A few official texts have no PDF: the OHADA
Treaty and its 2008 revision on ohada.org, the Nigerian Securities and Exchange Commission's circulars on
its own pages, an Executive Order on the State House's, and an Act of Ghana's Parliament repository kept
as a Word file. Their own words are the reading: nothing is guessed from a picture, and no second reading
checks them, so every page says it was read once (``one_reading``), as the National Industrial Court's
pages do, whose page reader this uses (ingestion.nicn).

A web page is read from the part of it that holds the text (CONTENT, by source); the site's menus, its
"Published" line and its download buttons are kept beside the reading as furniture. A Word file is read
from its own paragraphs and tables; one whose numbers Word draws from a list is refused, since the numbers
are not among its words and would be lost without a trace. The files are untrusted: a Word file's XML may
declare nothing (no DOCTYPE), and is read up to a size.

Only a file named for it is read (ingestion.countries.one_file.WEB_FILES, ingestion.countries.gh.documents.WORD_FILES,
ingestion.ng_web.FILES): a source's other pages are news.
"""

import io
import re
import xml.etree.ElementTree as ET
import zipfile

from ingestion import nicn

READER = "web-files-2026-12-16.1"
HTML = "text/html"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MEDIA = {".html": HTML, ".docx": DOCX}
LARGEST_XML = 30_000_000

# Where each source's pages keep the text, and what stands in for the site's own heading.
CONTENT = {
    "ohada-treaties": ".elementor-widget-theme-post-content",
    "sec": "main",
    "statehouse": ".news-detail-content",
}
PUBLISHED = re.compile(r"^(?P<title>.*\S)\s+(?P<line>Published:\s+\w+\s+\d{1,2},\s+\d{4})$", re.S)
# The button a page shows for a file it links to ("Download File pdf • 81.2 KB"): no words of the text.
DOWNLOAD = re.compile(r"^(?:.{0,160}\s)?(?:pdf|docx?)\s*•\s*[\d.]+\s*[KM]B$", re.I | re.S)


class NotReadable(ValueError):
    """A file this reader will not read, and why."""


class Article(nicn.Page):
    """A web page read into blocks from the part that holds its text."""

    def __init__(self, raw: bytes, selector: str):
        self.selector = selector
        super().__init__(raw)

    def _chrome(self) -> None:
        """Nothing to take away: the court portal's buttons are its own, and only the part that holds
        the text is read here."""

    def _container(self):
        found = self.soup.select(self.selector)
        if len(found) != 1:
            raise NotReadable(f"the page has {len(found)} parts matching {self.selector!r}, not one")
        return found[0]


def html_blocks(raw: bytes, selector: str) -> tuple[list[nicn.Block], list[str]]:
    """The page's blocks and its furniture."""
    page = Article(raw, selector)
    if page.images:
        # A picture in the text may hold words (a scanned table): said on the first page, never dropped.
        page.furniture.append(f"{len(page.images)} picture(s) on the page, not read")
    blocks = []
    for block in page.blocks:
        if block.rows is None:
            if DOWNLOAD.match(block.text):
                page.furniture.append(block.text)
                continue
            dated = PUBLISHED.match(block.text) if block.tag == "h1" else None
            if dated:
                page.furniture.append(dated.group("line"))
                block = nicn._slice(block, 0, dated.end("title"))
        blocks.append(block)
    return blocks, page.furniture


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
TOGGLES = {"b": "bold", "i": "italic"}


def _on(element) -> bool:
    return element is not None and element.get(f"{W}val", "true").lower() not in ("0", "false", "none", "off")


def _run_marks(run) -> dict:
    marks, properties = {}, run.find(f"{W}rPr")
    if properties is None:
        return marks
    for name, kind in TOGGLES.items():
        if _on(properties.find(f"{W}{name}")):
            marks[kind] = True
    if _on(properties.find(f"{W}u")):
        marks["underline"] = True
    raised = properties.find(f"{W}vertAlign")
    if raised is not None and raised.get(f"{W}val") in ("superscript", "subscript"):
        marks[raised.get(f"{W}val")] = True
    return marks


def _paragraph(element, ordinal: int) -> list[nicn.Block]:
    """A Word paragraph's lines (a typed line break opens another), deleted words left out."""
    properties = element.find(f"{W}pPr")
    align = None
    if properties is not None:
        found = properties.find(f"{W}jc")
        value = found.get(f"{W}val") if found is not None else None
        align = {"both": "justify", "start": "left", "end": "right"}.get(value, value)
        numbered = properties.find(f"{W}numPr/{W}numId")
        if numbered is not None and numbered.get(f"{W}val") != "0" and "".join(element.itertext()).strip():
            raise NotReadable("Word draws its paragraph numbers from a list: they are not among its words")
    lines, words = [], nicn.Words()
    for run in element.iter(f"{W}r"):
        marks = _run_marks(run)
        for part in run:
            if part.tag == f"{W}t":
                words.add(part.text or "", marks)
            elif part.tag in (f"{W}tab", f"{W}noBreakHyphen"):
                words.add(" " if part.tag.endswith("tab") else "-", marks)
            elif part.tag in (f"{W}br", f"{W}cr"):
                lines.append(words)
                words = nicn.Words()
            elif part.tag in (f"{W}footnoteReference", f"{W}endnoteReference"):
                raise NotReadable("it has footnotes, which this reader does not place")
    lines.append(words)
    out = []
    for line in lines:
        if line.empty():
            continue
        text, marks = line.take()
        out.append(
            nicn.Block(text=text, marks=marks, align=align, line=len(lines) > 1, ordinal=ordinal + len(out))
        )
    return out


def docx_blocks(raw: bytes) -> tuple[list[nicn.Block], list[str]]:
    """A Word file's paragraphs and tables, in order; its pictures said as furniture."""
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        info = archive.getinfo("word/document.xml")
        if info.file_size > LARGEST_XML:
            raise NotReadable(f"its text is {info.file_size} bytes of XML")
        data = archive.read(info)
        pictures = sum(name.startswith("word/media/") for name in archive.namelist())
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise NotReadable("its XML declares entities")
    body = ET.fromstring(data).find(f"{W}body")
    if body is None:
        raise NotReadable("it has no text")
    blocks: list[nicn.Block] = []
    for element in body:
        if element.tag == f"{W}p":
            blocks += _paragraph(element, len(blocks))
        elif element.tag == f"{W}tbl":
            rows = []
            for row in element.findall(f"{W}tr"):
                cells = []
                for cell in row.findall(f"{W}tc"):
                    span = cell.find(f"{W}tcPr/{W}gridSpan")
                    merged = cell.find(f"{W}tcPr/{W}vMerge")
                    if merged is not None:
                        raise NotReadable("a table of it joins cells down its rows")
                    text = " ".join(b.text for p in cell.iter(f"{W}p") for b in _paragraph(p, 0))
                    cells.append(
                        {
                            "text": text,
                            "row_span": 1,
                            "col_span": int(span.get(f"{W}val", "1")) if span is not None else 1,
                        }
                    )
                rows.append(cells)
            blocks.append(nicn.Block(text="", tag="table", rows=rows, ordinal=len(blocks)))
        elif element.tag not in (f"{W}sectPr", f"{W}bookmarkStart", f"{W}bookmarkEnd", f"{W}proofErr"):
            raise NotReadable(f"it holds a part this reader does not know ({element.tag.rsplit('}', 1)[-1]})")
    return blocks, [f"{pictures} picture(s) in the file, not read"] if pictures else []


def read(raw: bytes, suffix: str, source: str, sha256: str, naira: bool = False) -> dict:
    """The file's reading, in the shape the workbench reviews: sections of about one printed page, each
    flagged as read once. `naira` also restores a naira sign published as "?" (Nigeria's pages)."""
    if suffix == ".docx":
        blocks, furniture = docx_blocks(raw)
    elif source in CONTENT:
        blocks, furniture = html_blocks(raw, CONTENT[source])
    else:
        raise NotReadable(f"no place known for the text on {source}'s pages")
    units = nicn.split_long(nicn.body_units(blocks))
    if naira:
        for unit in units:
            nicn.check_text(unit)
    if not any(unit.rows or unit.text for unit in units):
        raise NotReadable("it has no text")
    shape = "Word file" if suffix == ".docx" else "web page"
    reading = nicn.reading(nicn.Judgment(units=units, furniture=furniture, shape=shape, title=""), sha256)
    reading["primary"] = {
        "reader": "official-word-file" if suffix == ".docx" else "official-web-page",
        "version": {"tool": "ingestion.web_files", "version": READER},
    }
    reading["checks"] = {
        "web_page": {
            "shape": shape,
            "pages_are": f"sections of the {shape}, cut between units; it prints no page numbers",
        }
    }
    return reading
