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
