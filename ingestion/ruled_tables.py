"""Tables a PDF draws with ruling lines, rebuilt from those lines and the page's own words.

A gazette table is drawn as thin filled rectangles (or stroked segments) for its cell borders; the
words in it are in the text layer. The rules give the grid, a border missing between two grid
cells merges them (a heading over two columns, a label over two rows), and each word goes to the
cell its centre lies in. The text is exactly as printed, typing slips included; nothing is read
again by a model.

Rules are read from the page's content stream with pypdf: the operators that build a path ("re",
"m", "l") and paint it ("f", "S", …), each point placed by the current transformation matrix,
clipping paths ("W n") ignored. Rules drawn inside form XObjects are not yet followed.
"""

import hashlib
from pathlib import Path

from pypdf import PdfReader
from pypdf.generic import ContentStream

PAINT = {b"f", b"f*", b"F", b"B", b"B*", b"b", b"b*", b"S", b"s"}
THIN = 2.5  # a rule is at most this thick, in points


def _times(m: list[float], n: list[float]) -> list[float]:
    """The matrix m then n, as PDF concatenates them ("cm" puts m before the current matrix)."""
    return [
        m[0] * n[0] + m[1] * n[2],
        m[0] * n[1] + m[1] * n[3],
        m[2] * n[0] + m[3] * n[2],
        m[2] * n[1] + m[3] * n[3],
        m[4] * n[0] + m[5] * n[2] + n[4],
        m[4] * n[1] + m[5] * n[3] + n[5],
    ]


def rules(page, upright: int = 0) -> list[tuple[float, float, float, float]]:
    """Every ruling line drawn on a pypdf page, as (x0, y0, x1, y1) with the origin at top left.
    The content stream is read directly (pypdf's text extraction skips pages without fonts). A page
    whose text layer was turned to read its sideways text (gazette_layout.upright) has its lines turned
    as far again."""
    height = float(page.mediabox.height)
    contents = page.get_contents()
    if contents is None:
        return []
    matrix, saved = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0], []
    pending: list[tuple] = []
    found: list[tuple[float, float, float, float]] = []

    def place(x, y):
        a, b, c, d, e, f = matrix
        return a * x + c * y + e, b * x + d * y + f

    for operands, operator in ContentStream(contents, page.pdf).operations:
        if operator == b"q":
            saved.append(matrix)
        elif operator == b"Q":
            matrix = saved.pop() if saved else matrix
        elif operator == b"cm":
            matrix = _times([float(v) for v in operands], matrix)
        elif operator == b"re":
            x, y, w, h = (float(v) for v in operands)
            pending.append(("rect", place(x, y), place(x + w, y + h)))
        elif operator == b"m":
            pending.append(("move", place(float(operands[0]), float(operands[1]))))
        elif operator == b"l":
            pending.append(("line", place(float(operands[0]), float(operands[1]))))
        elif operator in PAINT:
            last = None
            for item in pending:
                if item[0] == "rect":
                    (x0, y0), (x1, y1) = item[1], item[2]
                    x0, x1 = sorted((x0, x1))
                    y0, y1 = sorted((y0, y1))
                    if min(x1 - x0, y1 - y0) <= THIN and max(x1 - x0, y1 - y0) >= 4:
                        found.append((x0, height - y1, x1, height - y0))
                elif item[0] == "move":
                    last = item[1]
                elif item[0] == "line" and last is not None:
                    (x0, y0), (x1, y1) = last, item[1]
                    if abs(x0 - x1) < 1 or abs(y0 - y1) < 1:
                        found.append((min(x0, x1), height - max(y0, y1), max(x0, x1), height - min(y0, y1)))
                    last = item[1]
            pending.clear()
        elif operator == b"n":  # a clipping path, or one never painted
            pending.clear()
    return [turned(rule, page.rotation + upright, float(page.mediabox.width), height) for rule in found]


def turned(rule: tuple, rotation: int, width: float, height: float) -> tuple:
    """A rule found on the page as drawn (top-left origin), placed on the page as it is shown, turned by
    its /Rotate clockwise: where the text layer's words are (pdftotext places a turned page's words as it
    is shown; findings 2026-11-16, item 48: a rotated page's tables came out empty)."""
    x0, top0, x1, top1 = rule
    turn = rotation % 360
    if turn == 90:
        return (height - top1, x0, height - top0, x1)
    if turn == 180:
        return (width - x1, height - top1, width - x0, height - top0)
    if turn == 270:
        return (top0, width - x1, top1, width - x0)
    return rule


def _horizontal(rule) -> bool:
    return rule[3] - rule[1] < 3


def frames(found: list[tuple], tolerance: float = 2.0) -> list[list[tuple]]:
    """Rules that touch, grouped: each group frames one table."""
    groups: list[list[tuple]] = []
    for rule in found:
        touching = [
            group
            for group in groups
            if any(
                rule[0] - tolerance <= other[2]
                and other[0] - tolerance <= rule[2]
                and rule[1] - tolerance <= other[3]
                and other[1] - tolerance <= rule[3]
                for other in group
            )
        ]
        merged = [rule]
        for group in touching:
            merged += group
            groups.remove(group)
        groups.append(merged)
    return groups


def _positions(values: list[float], tolerance: float = 1.5) -> list[float]:
    runs: list[list[float]] = []
    for value in sorted(values):
        if runs and value - runs[-1][-1] <= tolerance:
            runs[-1].append(value)
        else:
            runs.append([value])
    return [sum(run) / len(run) for run in runs]


def table(frame: list[tuple], words: list[dict]) -> dict | None:
    """The table one frame draws: its cells with their spans and words, rows in order."""
    across = [r for r in frame if _horizontal(r)]
    down = [r for r in frame if r[2] - r[0] < 3]
    ys = _positions([(r[1] + r[3]) / 2 for r in across])
    xs = _positions([(r[0] + r[2]) / 2 for r in down])
    if len(ys) < 2 or len(xs) < 2:
        return None

    def border_down(x, top, bottom):
        middle = (top + bottom) / 2
        return any(abs((r[0] + r[2]) / 2 - x) < 1.5 and r[1] - 1 <= middle <= r[3] + 1 for r in down)

    def border_across(y, left, right):
        middle = (left + right) / 2
        return any(abs((r[1] + r[3]) / 2 - y) < 1.5 and r[0] - 1 <= middle <= r[2] + 1 for r in across)

    rows, columns = len(ys) - 1, len(xs) - 1
    parent = {(i, j): (i, j) for i in range(rows) for j in range(columns)}

    def root(unit):
        while parent[unit] != unit:
            parent[unit] = parent[parent[unit]]
            unit = parent[unit]
        return unit

    for i in range(rows):
        for j in range(columns):
            if j + 1 < columns and not border_down(xs[j + 1], ys[i], ys[i + 1]):
                parent[root((i, j + 1))] = root((i, j))
            if i + 1 < rows and not border_across(ys[i + 1], xs[j], xs[j + 1]):
                parent[root((i + 1, j))] = root((i, j))
    cells: dict[tuple, list[tuple]] = {}
    for unit in parent:
        cells.setdefault(root(unit), []).append(unit)
    placed = []
    for units in cells.values():
        top, bottom = min(u[0] for u in units), max(u[0] for u in units)
        left, right = min(u[1] for u in units), max(u[1] for u in units)
        box = (xs[left], ys[top], xs[right + 1], ys[bottom + 1])
        inside = [
            w
            for w in words
            if box[0] <= (w["xmin"] + w["xmax"]) / 2 < box[2]
            and box[1] <= (w["ymin"] + w["ymax"]) / 2 < box[3]
        ]
        inside.sort(key=lambda w: (round((w["ymin"] + w["ymax"]) / 8), w["xmin"]))
        placed.append(
            {
                "row": top,
                "column": left,
                "row_span": bottom - top + 1,
                "col_span": right - left + 1,
                "text": " ".join(w["text"] for w in inside),
                "words": inside,
            }
        )
    by_row = [sorted((c for c in placed if c["row"] == i), key=lambda c: c["column"]) for i in range(rows)]
    by_row = [row for row in by_row if row]
    # The header: the first row and the rows its tallest cell reaches down over.
    header = max((c["row_span"] for c in by_row[0]), default=1) if by_row else 0
    strip = [[{k: c[k] for k in ("text", "row_span", "col_span")} for c in row] for row in by_row]
    return {
        "box": (xs[0], ys[0], xs[-1], ys[-1]),
        "header_rows": strip[:header] if len(strip) > header else [],
        "body_rows": strip[header:] if len(strip) > header else strip,
        "words": [w for c in placed for w in c["words"]],
        "columns": columns,
    }


def page_tables(
    page, words: list[dict], width: float, language_columns: int = 1, drawn: list[tuple] | None = None
) -> list[dict]:
    """The content tables on one page. On a page printed in language columns, a frame as wide as
    the page is the frame of the columns themselves, not a table in the law. `drawn` are the page's
    rules, when they have been read already."""
    out = []
    for frame in frames(rules(page) if drawn is None else drawn):
        found = table(frame, words)
        if not found:
            continue
        x0, y0, x1, y1 = found["box"]
        if x1 - x0 < 30 or y1 - y0 < 12:
            continue
        if language_columns > 1 and x1 - x0 > 0.45 * width:
            continue
        if found["columns"] < 2 and len(found["body_rows"]) + len(found["header_rows"]) < 2:
            continue  # a box around a paragraph, not a table
        out.append(found)
    return out


def document_tables(pdf: Path, pages: list[dict], layouts: list[int]) -> dict[int, list[dict]]:
    """Content tables of every page of a PDF, keyed by page number; `pages` are its text-layer words
    per page and `layouts` the number of language columns measured on each. Ruled tables first;
    then, on pages not set in the three language columns, a table of lined-up amounts drawn
    without lines (aligned_tables), its code columns learnt from all its pages."""
    from ingestion import aligned_tables

    reader = PdfReader(str(pdf))
    found: dict[int, list[dict]] = {}
    rest: dict[int, list[dict]] = {}
    drawn: dict[int, list[tuple]] = {}
    for number, (page, words) in enumerate(zip(reader.pages, pages, strict=False), 1):
        drawn[number] = rules(page, words.get("upright", 0))
        tables = page_tables(page, words["words"], words["width"], layouts[number - 1], drawn[number])
        if layouts[number - 1] != 3 and tables:
            # A small ruled box over the heading of a table drawn without lines is that table's
            # heading ("Domestically financed / Externally financed"), not a table of its own.
            lined_up = aligned_tables.page_table(words["words"], words["width"])
            if lined_up and _a_table(lined_up, drawn[number], layouts[number - 1]):
                top, bottom = lined_up["box"][1] - 80, lined_up["box"][3]
                tables = [
                    t
                    for t in tables
                    if not (len(t["header_rows"]) + len(t["body_rows"]) <= 2 and top <= t["box"][1] <= bottom)
                ]
        if tables:
            found[number] = tables
        taken = {id(w) for table in tables for w in table["words"]}
        rest[number] = [w for w in words["words"] if id(w) not in taken]
    unlined = [n for n in rest if layouts[n - 1] != 3]
    columns = aligned_tables.document_code_columns([(rest[n], pages[n - 1]["width"]) for n in unlined])
    for number in unlined:
        width = pages[number - 1]["width"]
        heading = aligned_tables.signature(rest[number], width)
        table = aligned_tables.page_table(rest[number], width, columns.get(heading[0]) if heading else None)
        if table and _a_table(table, drawn[number], layouts[number - 1]):
            found.setdefault(number, []).append(table)
    for number, tables in list(found.items()):
        if takes_whole_page(tables, pages[number - 1]):
            found[number] = [t for t in tables if not _is_text(t)]
            if not found[number]:
                del found[number]
    return found


def _a_table(table: dict, drawn: list[tuple], columns: int) -> bool:
    """Whether a table of lined-up amounts (aligned_tables.page_table) is one: its amounts stand in columns
    (aligned_tables.lined_up), or it is drawn with rules both ways (a table whose frame was set aside as
    the frame of the page's language columns, page_tables), or its lines are set in cells
    (aligned_tables.set_in_cells). Otherwise it is lines of text a few of which end in a figure: page_table
    takes every line from the first of them to the last, and their ends fill the amount columns (the 1963
    territorial law: a commune's population at the end of each paragraph, French and Kinyarwanda side by
    side, read as one table holding both languages). Before 2026-12-18 only such a table holding a whole
    page was read as text (_is_text, which still decides there)."""
    from ingestion import aligned_tables

    if aligned_tables.lined_up(table):
        return True
    x0, y0, x1, y1 = table["box"]
    crossing = [
        r for r in drawn if r[0] <= x1 + 10 and r[2] >= x0 - 10 and r[1] <= y1 + 10 and r[3] >= y0 - 10
    ]
    across = sum(1 for r in crossing if r[3] - r[1] < 3)
    down = sum(1 for r in crossing if r[2] - r[0] < 3)
    if across and down and across + down >= 4:
        return True
    # Two columns of text at most: the columns measured on a page of a table are often the table's own.
    return aligned_tables.set_in_cells(table, min(columns, 2)) >= 0.25


def takes_whole_page(tables: list[dict], page: dict) -> bool:
    """Whether tables hold all of a page's words, but for a mark or a page number too narrow to be a column."""
    from ingestion import gazette_layout

    inside = {id(w) for table in tables for w in table["words"]}
    return not gazette_layout.columns({**page, "words": [w for w in page["words"] if id(w) not in inside]})


def _is_text(table: dict) -> bool:
    """Whether a "table" holding a whole page is the page's text: a frame drawn around it, all its words in
    one cell (the African Civil Aviation Commission's constitution, each page in a double border), or lines
    of text of which a few end in a figure (aligned_tables.lined_up; in part of a page, _a_table decides).
    Read as a table, the text's articles and its two languages side by side would be lost in the cells."""
    from ingestion import aligned_tables

    if "amount_columns" in table:
        return not aligned_tables.lined_up(table)
    cells = [cell for row in table["header_rows"] + table["body_rows"] for cell in row]
    return sum(bool(cell["text"].strip()) for cell in cells) <= 1


def image_coverage(page) -> float:
    """How much of a pypdf page its images cover (0 to 1): a page that is one picture is a scan,
    whatever text layer someone has laid over it."""
    width, height = float(page.mediabox.width), float(page.mediabox.height)
    resources = page.get("/Resources") or {}
    images = resources.get("/XObject") or {}
    contents = page.get_contents()
    if contents is None or not width or not height:
        return 0.0
    area = _image_area(contents, images, page.pdf, [1.0, 0.0, 0.0, 1.0, 0.0, 0.0], 0)
    return min(1.0, area / (width * height))


def _image_area(contents, images, pdf, matrix: list[float], depth: int) -> float:
    """The area the images drawn by a content stream cover, those inside its form objects included
    (a scan wrapped in a form is still a scan; findings 2026-11-16, item 48), forms nested four deep at
    most."""
    saved, area = [], 0.0
    for operands, operator in ContentStream(contents, pdf).operations:
        if operator == b"q":
            saved.append(matrix)
        elif operator == b"Q":
            matrix = saved.pop() if saved else matrix
        elif operator == b"cm":
            matrix = _times([float(v) for v in operands], matrix)
        elif operator == b"Do":
            found = images.get(operands[0])
            found = found.get_object() if found is not None else None
            if found is None:
                continue
            if found.get("/Subtype") == "/Image":
                area += abs(matrix[0] * matrix[3] - matrix[1] * matrix[2])
            elif found.get("/Subtype") == "/Form" and depth < 4:
                own = [float(v) for v in found.get("/Matrix", [1, 0, 0, 1, 0, 0])]
                inner = ((found.get("/Resources") or {}).get("/XObject")) or images
                area += _image_area(found, inner, pdf, _times(own, matrix), depth + 1)
    return area


# Files whose words are drawn as many small pictures: no page is one picture, and the text layer holds only
# the page number, so without this their pages would be neither scans nor text. The National Bank of Rwanda's
# Directive 3160/2021-00026 [613] on the definition of micro-insurance.
WORDS_AS_PICTURES = {"be8d04a9e47a1bb3d0daaf5a9fdcd1adf7f4f8f20dcebaad3260bbf469b2963e"}


def image_pages(pdf: Path, threshold: float = 0.6) -> set[int]:
    """Pages of a PDF that are pictures of a page (scans), numbered from 1."""
    pages = PdfReader(str(pdf)).pages
    if hashlib.sha256(Path(pdf).read_bytes()).hexdigest() in WORDS_AS_PICTURES:
        return set(range(1, len(pages) + 1))
    return {n for n, page in enumerate(pages, 1) if image_coverage(page) > threshold}
