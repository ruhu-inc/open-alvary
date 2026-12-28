"""A provision and a rule's message in the words a reviewer reads: "section 15(c)", never "sec_15__para_c"."""

import re

KINDS = {"contents_entry": "contents entry", "document": "the text", "preamble": "the preamble"}
ADDRESS = re.compile(
    r"\b(?:sec|art|subsec|para|subpara|sch|sched|chap|part|dvs|subdvs|title|annex|order|op|al)_[\w.]*\w"
)
NAMES = {
    "sec": "section",
    "art": "article",
    "subsec": "subsection",
    "para": "paragraph",
    "subpara": "subparagraph",
    "sch": "schedule",
    "sched": "schedule",
    "chap": "chapter",
    "dvs": "division",
    "subdvs": "subdivision",
    "op": "opinion",
    "al": "paragraph",
}


def named(node):
    """A provision as a reviewer says it: "section 14", "paragraph (a)", "Article One"."""
    if node is None:
        return "no provision"
    if node.kind == "document":
        return "the opening of the text"
    kind = KINDS.get(node.kind, node.kind.replace("_", " "))
    label = (node.label or "").strip().rstrip(".:")
    # The page prints the word itself: "Article 8", "Art. 8", "Ingingo ya 8", "SCHEDULE".
    if re.match(r"[^\W\d_]{2,}[.\s]", label) or label.lower() == node.kind:
        return label
    return f"{kind} {label}" if label else f"{kind} “{node.heading}”" if node.heading else kind


def placed(node):
    """A provision with the one it is in, as a citation has it: "section 15(1)(c)", "article 8"."""
    chain = [node]
    while chain[-1].kind in ("subsection", "paragraph", "subparagraph") and chain[-1].parent:
        chain.append(chain[-1].parent)
    outer = chain[-1]
    inner = [n.label.strip().rstrip(".") for n in reversed(chain[:-1]) if n.label]
    if not inner or outer.kind == "document" or any(not re.fullmatch(r"\(\w+\)", i) for i in inner):
        return named(node) + (f" of {named(outer)}" if chain[1:] and outer.kind != "document" else "")
    return named(outer) + "".join(inner)


def titled(node):
    """A provision with its heading, as a list of changes names it: "Section 3 Commencement"."""
    if node is None:
        return None
    said = placed(node)
    said = said[0].upper() + said[1:]
    return f"{said} {node.heading}" if node.heading and node.heading not in said else said


def _changed(was, now):
    """What became of one provision, where the words of the text are the same before and after."""
    if was is None:
        return ["added"]
    if now is None:
        return ["removed"]
    found = []
    if now.kind != was.kind:
        found.append(f"was a {KINDS.get(was.kind, was.kind.replace('_', ' '))}")
    if (now.parent and now.parent.locator) != (was.parent and was.parent.locator):
        found.append(f"moved into {placed(now.parent)}" if now.parent else "moved to the top level")
    if now.start != was.start:
        found.append("starts earlier" if now.start < was.start else "starts later")
    if now.end != was.end:
        found.append("ends earlier" if now.end < was.end else "ends later")
    if now.target != was.target:
        found.append("opens another provision")
    return found or ["changed"]


def told(before, after, change):
    """A structure correction's changes for the person who checks them on the page: each provision by
    name, what became of it, its page, and the words it now starts and ends with."""
    old, new = ({n.locator: n for n in text.structure.nodes} for text in (before, after))
    raw = after.serialized.text.encode()

    def words(node):
        return " ".join(raw[node.start : node.end].decode(errors="replace").split())

    parts, dealt = [], sorted(change["changed_parts"], key=lambda k: (new.get(k) or old[k]).start)
    for key in dealt:
        was, now = old.get(key), new.get(key)
        node = now or was
        if node.kind == "document":
            continue
        text = words(node)
        parts.append(
            {
                "name": titled(node),
                "page": node.page_start,
                "last_page": node.page_end,
                "changes": _changed(was, now),
                "starts": text[:80] + ("…" if len(text) > 80 else ""),
                "ends": "…" + text[-80:] if len(text) > 80 else "",
            }
        )

    def opened(nodes, key):
        entry = nodes.get(key)
        return titled(nodes.get(entry.target)) if entry else None

    return {
        "parts": parts,
        "links": [
            {
                "entry": titled(new.get(key) or old[key]),
                "before": opened(old, key),
                "after": opened(new, key),
            }
            for key in change["affected_links"]
        ],
        "names": {key: titled(new.get(key) or old[key]) for key in change["changed_parts"]},
    }


def spoken(message, nodes):
    """A rule's message without the addresses it is written in: "sec_15__para_c" is "section 15(c)"."""

    def said(found):
        if found[0] in nodes:
            return placed(nodes[found[0]])
        parts = [part.split("_", 1) for part in found[0].split("__")]
        return ", ".join(f"{NAMES.get(kind, kind)} {''.join(rest)}".strip() for kind, *rest in parts)

    message = message.replace("; a misread number?", ". Is the number misread?")
    message = re.sub(r" ?\((?:published as )?[a-z]+_[\w.]+\)", "", message)
    return ADDRESS.sub(said, message)


def messages(text):
    """The text's warnings as a reviewer reads them."""
    nodes = {n.locator: n for n in text.structure.nodes}
    return [spoken(issue.message, nodes) for issue in text.warnings]
