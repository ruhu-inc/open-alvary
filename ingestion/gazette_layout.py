"""How a gazette page is laid out, before it is read: text layer or scan, columns, languages.

Rwanda's Official Gazette prints Kinyarwanda, English and French; whether a page carries them side by
side in columns or one after another, and whether its text layer can be trusted, decides how it is
read. This probe takes every word the PDF's own text layer holds, with its position (poppler's
`pdftotext -bbox-layout`, run in the sealed container used for OCR: no network, read-only input),
finds the columns from the gaps no line crosses, and guesses each column's language from its words.
It reads nothing aloud to any service; it only measures.
"""

import os
import re
import subprocess
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

from ingestion.tools import run_tool

SANDBOX_IMAGE = "open-alvary-ocr"

# Words that mark a language in legislative text (lower-case, whole words).
MARKERS = {
    "rw": {
        "ya",
        "na",
        "mu",
        "ku",
        "cyangwa",
        "ingingo",
        "itegeko",
        "iteka",
        "kandi",
        "ry",
        "rw",
        "by",
        "bya",
        "rya",
        "ni",
        "iyo",
        "ibi",
        "uko",
        "rwanda",
        "repubulika",
        "y",
        "w",
        "z",
        "ishyirwaho",
        "minisitiri",
    },
    "en": {
        "the",
        "of",
        "and",
        "article",
        "shall",
        "law",
        "this",
        "is",
        "in",
        "to",
        "by",
        "order",
        "be",
        "which",
        "or",
        "on",
        "chapter",
        "section",
        "minister",
        "republic",
    },
    "fr": {
        "de",
        "la",
        "le",
        "et",
        "des",
        "les",
        "du",
        "loi",
        "article",
        "est",
        "en",
        "par",
        "au",
        "aux",
        "une",
        "un",
        "sur",
        "chapitre",
        "arrêté",
        "ministre",
        "république",
    },
}


class _Words(HTMLParser):
    """Pages and their words from pdftotext's -bbox-layout output."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.pages: list[dict] = []
        self._word: dict | None = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "page":
            self.pages.append({"width": float(attrs["width"]), "height": float(attrs["height"]), "words": []})
        elif tag == "word" and self.pages:
            self._word = {k: float(attrs[k]) for k in ("xmin", "ymin", "xmax", "ymax")} | {"text": ""}

    def handle_endtag(self, tag):
        if tag == "word" and self._word is not None:
            self.pages[-1]["words"].append(self._word)
            self._word = None

    def handle_data(self, data):
        if self._word is not None:
            self._word["text"] += data


# pdfinfo's "Page   3 rot:   90": the quarter turns a file asks a viewer to give its pages.
ROTATION = re.compile(r"^Page\s+(\d+)\s+rot:\s+(\d+)", re.MULTILINE)
# Between pdfinfo's rotations and pdftotext's words in one sandbox run's output.
RUN_BREAK = "<!-- pdftotext -->"


def rotations(pdfinfo: str) -> dict[int, int]:
    return {int(page): int(turn) % 360 for page, turn in ROTATION.findall(pdfinfo or "")}


def words(bbox_html: str, turned: dict[int, int] | None = None) -> list[dict]:
    """Pages and their words. pdftotext places a turned page's words on the page as it is shown
    (a Gazette issue's landscape pages, /Rotate 90 or 270) but states its size unturned, so such a
    page's width and height are swapped here (``turned``, from pdfinfo): every position is then a share
    of the page it is on, as Google's OCR of the page image gives its words."""
    parser = _Words()
    parser.feed(bbox_html)
    pages = parser.pages
    for number, page in enumerate(pages, 1):
        if (turned or {}).get(number, 0) in (90, 270):
            page["width"], page["height"] = page["height"], page["width"]
    # A page with no size is a reference to a page missing from a damaged file (RLRC's 2003
    # Constitution lists 60 pages and holds 49); poppler repeats another page's words on it. It
    # keeps its place, so the pages after it keep their numbers, but nothing is read from it.
    sized = [p for p in pages if p["width"] and p["height"]]
    for page in pages:
        if not page["width"] or not page["height"]:
            like = sized[-1] if sized else {"width": 595.0, "height": 842.0}  # A4 if none is sized
            page.update(width=like["width"], height=like["height"], words=[], missing=True)
        else:
            upright(page)
    return pages


# A page is set sideways when at least this share of its words of four letters or more, and at least this
# many of them, stand taller than they are wide (a word of four letters printed upright never does; one of
# three, in large type set sideways, can be as wide as it is tall: the Special issue of 09/12/2015, page 4).
SIDEWAYS_SHARE = 0.8
SIDEWAYS_WORDS = 5


def turn_box(box, turn: int, width: float = 1.0, height: float = 1.0) -> tuple:
    """A box (x0, y0, x1, y1, origin top left) on a page `width` by `height`, placed on that page turned
    `turn` degrees clockwise (whose width is then its height). Sizes of 1 turn a box given in fractions."""
    x0, y0, x1, y1 = box
    turn %= 360
    if turn == 90:
        return (height - y1, x0, height - y0, x1)
    if turn == 180:
        return (width - x1, height - y1, width - x0, height - y0)
    if turn == 270:
        return (y0, width - x1, y1, width - x0)
    return (x0, y0, x1, y1)


def sideways(words: list[dict]) -> int:
    """The quarter turn, clockwise, that sets upright a page whose lines are printed up or down it though
    the page itself is not turned (pdfinfo's rot 0: Law 09/2015 in Official Gazette no 16 of 20/04/2015,
    its budget tables printed across the page). Each word is then taller than it is wide. Which way its
    lines run is read from the order the text layer gives a line's words: up the page (from the bottom
    left) is set upright by 90, down it (from the top right) by 270. 0 for a page printed upright."""
    long = [w for w in words if len(w["text"].strip()) >= 4]
    tall = [w for w in long if w["ymax"] - w["ymin"] > w["xmax"] - w["xmin"]]
    if len(tall) < SIDEWAYS_WORDS or len(tall) < SIDEWAYS_SHARE * len(long):
        return 0
    up = down = 0
    for a, b in zip(words, words[1:], strict=False):
        thin = min(a["xmax"] - a["xmin"], b["xmax"] - b["xmin"])
        shared = min(a["xmax"], b["xmax"]) - max(a["xmin"], b["xmin"])
        if thin <= 0 or shared < 0.5 * thin:
            continue  # not two words of one line printed up or down the page
        if b["ymax"] <= a["ymin"] + 1:
            up += 1
        elif b["ymin"] >= a["ymax"] - 1:
            down += 1
    if up == down:
        return 0
    return 90 if up > down else 270


def upright(page: dict) -> dict:
    """A page set sideways (``sideways``) is turned upright: its words are placed on the page as its text
    reads, its width and height swap, and ``upright`` records the turn, so that what is placed on the page
    image (``rw_gazette._box``) and the ruled lines drawn on the page (``ruled_tables``) can be turned to
    match. Its words were otherwise read as slivers one line high, in no column or in the wrong order."""
    turn = sideways(page["words"])
    if not turn:
        return page
    width, height = page["width"], page["height"]
    for word in page["words"]:
        box = turn_box((word["xmin"], word["ymin"], word["xmax"], word["ymax"]), turn, width, height)
        word.update(xmin=box[0], ymin=box[1], xmax=box[2], ymax=box[3])
    page.update(width=height, height=width, upright=turn)
    return page


def shown(page: dict) -> tuple[float, float]:
    """A page's width and height as the page image shows it, before any turn ``upright`` gave it."""
    if page.get("upright") in (90, 270):
        return page["height"], page["width"]
    return page["width"], page["height"]


def from_ocr(reading: dict, page: dict) -> dict:
    """A scanned page with the words Google's OCR read on it, placed as a text layer places them
    (points from the top left of the page), in place of whatever text layer the scan carries. The OCR
    places words on the page image: a page its text layer had turned upright is measured as shown, and
    turned again if the words read on it are set sideways."""
    width, height = shown(page)
    words = [
        {
            "xmin": w["x0"] * width,
            "ymin": w["y0"] * height,
            "xmax": w["x1"] * width,
            "ymax": w["y1"] * height,
            "text": w["text"],
            "confidence": w.get("confidence", 1.0),
        }
        for w in reading["words"]
    ]
    unturned = {k: v for k, v in page.items() if k != "upright"}
    return upright({**unturned, "width": width, "height": height, "words": words, "read_by": "ocr"})


def language(texts: list[str]) -> tuple[str | None, dict]:
    """The language whose marker words are most frequent, with the counts behind the guess."""
    tokens = [t for text in texts for t in re.findall(r"[a-zàâçéèêëîïôûùüÿœ']+", text.lower())]
    counts = Counter()
    for token in tokens:
        for code, markers in MARKERS.items():
            if token.strip("'") in markers:
                counts[code] += 1
    if not counts:
        return None, {}
    best, score = counts.most_common(1)[0]
    total = sum(counts.values())
    return (best if score >= 3 and score / total >= 0.5 else None), dict(counts)


def columns(page: dict, min_gap: float = 0.004, bins: int = 400) -> list[tuple[float, float]]:
    """Column spans from the vertical gaps that (almost) no line crosses; the Gazette's gutters
    between its language columns are about 6 pt."""
    width = page["width"]
    if not page["words"]:
        return []
    cover = [0] * bins
    for word in page["words"]:
        first = max(0, int(word["xmin"] / width * bins))
        last = min(bins - 1, int(word["xmax"] / width * bins))
        for b in range(first, last + 1):
            cover[b] += 1
    occupied = [b for b, n in enumerate(cover) if n > 0]
    if not occupied:
        return []
    left, right = occupied[0], occupied[-1]
    threshold = max(1, len(page["words"]) * 0.004)  # a stray word or two may cross a gutter
    spans, start = [], left
    b = left
    while b <= right:
        if cover[b] < threshold:
            gap_start = b
            while b <= right and cover[b] < threshold:
                b += 1
            if (b - gap_start) / bins >= min_gap and gap_start > start:
                spans.append((start, gap_start))
                start = b
        b += 1
    spans.append((start, right + 1))
    spans = [(s / bins * width, e / bins * width) for s, e in spans if e > s]
    # Discard slivers (page numbers, marginal marks) narrower than a tenth of the text width.
    text_width = (right - left) / bins * width
    return [(s, e) for s, e in spans if (e - s) >= 0.1 * text_width]


def analyse(pages: list[dict]) -> list[dict]:
    out = []
    for number, page in enumerate(pages, 1):
        spans = columns(page)
        cols = []
        for x0, x1 in spans:
            inside = [w["text"] for w in page["words"] if x0 <= (w["xmin"] + w["xmax"]) / 2 < x1]
            lang, counts = language(inside)
            cols.append(
                {
                    "x0": round(x0, 1),
                    "x1": round(x1, 1),
                    "words": len(inside),
                    "language": lang,
                    "markers": counts,
                }
            )
        n = len(page["words"])
        out.append(
            {
                "page": number,
                "words": n,
                "text_layer": n >= 20,
                "columns": cols,
                "layout": "no_text"
                if n < 20
                else {1: "single", 2: "two_columns", 3: "three_columns"}.get(
                    len(cols), f"{len(cols)}_columns"
                ),
                "languages": [c["language"] for c in cols],
            }
        )
    return out


def text_layer(pdf: Path) -> list[dict]:
    """Every page's words with their positions, from the PDF's text layer, read inside the sealed
    container (no network, read-only input). In a cloud job, whose own container is the sandbox
    (ALVARY_TEXT_LAYER=direct), pdftotext is run there directly."""
    if os.environ.get("ALVARY_TEXT_LAYER") == "direct":
        completed = run_tool(
            ["pdftotext", "-bbox-layout", "-enc", "UTF-8", str(pdf), "-"],
            capture_output=True,
            text=True,
            timeout=600,
            check=True,
        )
        info = run_tool(  # a damaged file's pdfinfo may fail: its pages are then read unturned
            ["pdfinfo", "-f", "1", "-l", "99999", str(pdf)], capture_output=True, text=True, timeout=600
        )
        return words(completed.stdout, rotations(info.stdout))
    completed = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--read-only",
            "--tmpfs",
            "/tmp",
            "--cap-drop",
            "ALL",
            "-v",
            f"{Path(pdf).resolve()}:/in/doc.pdf:ro",
            SANDBOX_IMAGE,
            f"pdfinfo -f 1 -l 99999 /in/doc.pdf 2>/dev/null; echo '{RUN_BREAK}';"
            " pdftotext -bbox-layout -enc UTF-8 /in/doc.pdf -",
        ],
        capture_output=True,
        text=True,
        timeout=600,
        check=True,
    )
    info, _, html = completed.stdout.partition(RUN_BREAK)
    return words(html, rotations(info))


def probe(pdf: Path) -> list[dict]:
    """Per-page layout of a PDF, measured from its text layer inside the sealed container."""
    return analyse(text_layer(pdf))


def summary(pages: list[dict]) -> dict:
    layouts = Counter(p["layout"] for p in pages)
    orders = Counter(tuple(p["languages"]) for p in pages if p["layout"] == "three_columns")
    return {
        "pages": len(pages),
        "with_text_layer": sum(p["text_layer"] for p in pages),
        "layouts": dict(layouts),
        "three_column_language_orders": {" | ".join(map(str, k)): v for k, v in orders.most_common()},
    }
