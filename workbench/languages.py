"""A law's language versions, provision by provision, from the structure each one is reviewed with (S2).

The comparison only points: a provision one version has and another lacks may be a page read wrongly, a
number misread, or the way the law was printed. Nothing is copied from one language to another."""

PROVISIONS = ("section", "article")
APART = ("quotation", "contents", "contents_entry", "notice", "opinion")
SHOWN = 600  # characters of each provision set beside the others


def provisions(text) -> list[dict]:
    """The numbered provisions of one version in printed order, keyed by their address in the text."""
    raw = text.serialized.text.encode()
    found = []

    def walk(node):
        if node.kind in APART:
            return
        if node.kind in PROVISIONS:
            words = raw[node.start : node.end].decode()
            opening, _, rest = words.partition("\n")
            if node.heading and rest and node.heading in opening:
                words = rest  # its number and title are given beside it
            found.append(
                {
                    "address": node.locator,
                    "marker": node.label,
                    "title": node.heading,
                    "text": words[:SHOWN].strip(),
                    "page": node.page_start,
                }
            )
            return  # what is inside a provision is read with it
        for child in node.children:
            walk(child)

    walk(text.structure.root)
    return found


def compare(versions: dict[str, list[dict]]) -> dict:
    """Every provision once, each with every version's own; and what each version lacks. A version with no
    provisions at all is named apart: it was not read into provisions, so it lacks none in particular."""
    unread = [language for language, found in versions.items() if not found]
    read = {language: {p["address"]: p for p in found} for language, found in versions.items() if found}
    order: list[str] = []
    for found in read.values():
        # A provision only this version has goes after the one it follows there, not at the end.
        after = -1
        for address in found:
            if address in order:
                after = order.index(address)
            else:
                after += 1
                order.insert(after, address)
    rows = [
        {
            "address": address,
            "number": next(found[address]["marker"] for found in read.values() if address in found),
            "versions": {language: read.get(language, {}).get(address) for language in versions},
            "complete": all(address in found for found in read.values()),
        }
        for address in order
    ]
    return {
        "rows": rows,
        "unread": unread,
        "missing": {
            language: [row["number"] for row in rows if row["address"] not in found]
            for language, found in read.items()
        },
    }
