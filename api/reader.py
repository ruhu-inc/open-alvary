"""The website's reader projection, ``reader-1`` (PRD-04): one public text and only what the record page
uses to lay it out. The keyed API keeps the full node record; this is not it and never replaces it.

A node is sent in one of two shapes. A full node is something the page can head, list or link to; an
indentation node (a subsection, paragraph or subparagraph) says how far its words are set in and what its
address is, so a link to one opens there. Nodes
come in document order and carry no parent: the page reads nesting from their spans, which is sound only
where spans and parents agree, so that is confirmed here for every text, and a text where they do not is
sent with no nodes and shown plain.
"""

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, date, datetime

SCHEMA = "reader-1"
MAX_TEXT_BYTES = 2 * 1024 * 1024  # one answer of the record page's text (PRD-05)
INDENTS = frozenset({"subsection", "paragraph", "subparagraph"})
UNSENT = frozenset({"definition", "quotation"})  # the page lays their words out as the text around them
JUDGMENT = frozenset({"opinion", "order"})


def choice_key(value):
    """Opaque catalogue keys. Same canonical encoding as the activation journal."""
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def choice_scope(version):
    return choice_key([version.language, version.component_role or "main", version.component_key])


def reader_text(
    texts: Sequence,
    record_language=None,
    version_id=None,
    language=None,
    *,
    preferences=None,
    component=False,
):
    """The text the record page opens among a record's public ones (PRD-03), and how it was chosen:
    ``(text, matched, missed)``. The one named by ID; else the latest in the language asked for; else the
    latest in the record's own language; else the latest in the first language by code. ``missed`` lists
    what was asked for and is not there. A choice of what to show first, never a statement of which text
    is in force or which language prevails. With no text, all three are None."""
    if not texts:
        return None, None, None

    def latest(wanted, *, prefer_main: bool = True):
        group = [t for t in texts if wanted and t.language.casefold() == wanted.casefold()]
        if prefer_main:
            main_group = [t for t in group if getattr(t, "component_role", None) in (None, "main")]
            if main_group:
                group = main_group
        replaced = {t.prior_version_id for t in group if t.prior_version_id}
        # Texts that name each other as replaced leave none: then all of them count.
        candidates = [t for t in group if t.id not in replaced] or group
        chosen = max(candidates, key=age, default=None)
        if chosen and preferences:
            # A default never crosses the eligible language/component boundary
            # and never takes priority over a requested public version.
            scope = choice_scope(chosen)
            allowed = {choice_key(t.id): t for t in candidates if choice_scope(t) == scope}
            for key in preferences.get(scope, []):
                if key in allowed:
                    return allowed[key]
        return chosen

    missed = []
    if version_id is not None:
        for text in texts:
            if text.id == version_id:
                return text, "version", []  # the language, if one was sent too, is not looked at
        missed.append("version")
    if preferences and not component:
        # A named annex can still open by id. Losing the main must never
        # promote an annex or a separate opinion into its place.
        texts = [t for t in texts if t.component_role in (None, "main")]
        if not texts:
            return None, None, None
    if language is not None:
        if found := latest(language):
            return found, "language", missed
        missed.append("language")
    first = min(t.language.casefold() for t in texts)
    return latest(record_language) or latest(first), "default", missed


def age(text) -> tuple:
    """Which of a record's texts is latest: by the date it takes effect, then when its file was retrieved, then
    when it was approved (texts read from one file share a retrieval time: a later review of it is the later
    text), and only then by ID."""
    verified = text.content_verified_at or datetime.min.replace(tzinfo=UTC)
    return (text.effective_from or date.min, text.retrieved_at, verified, text.id)


def _component_order(text) -> int:
    role = getattr(text, "component_role", None)
    if role in (None, "main"):
        return 0
    order = getattr(text, "component_order", None)
    return int(order) if isinstance(order, int) else 1


def listed(texts: Sequence) -> list[dict]:
    """A record's public texts without their words, sorted by integer component_order, then language code,
    and within each (component, language) group latest first by age (matching the reader spec)."""
    component_fields = (
        "component_role",
        "component_key",
        "component_order",
        "component_title",
        "component_pages",
        "component_status_override",
        "component_status_note",
        "document_id",
    )
    groups: dict[tuple[int, str], list] = {}
    for text in texts:
        key = (_component_order(text), text.language.casefold())
        groups.setdefault(key, []).append(text)
    out = []
    for key in sorted(groups):
        for text in sorted(groups[key], key=age, reverse=True):
            row = text.model_dump(mode="json", include={"id", "language", "effective_from", "retrieved_at"})
            for name in component_fields:
                val = getattr(text, name, None)
                if val is not None:
                    row[name] = val
            out.append(row)
    return out


def reader_nodes(nodes: Sequence) -> list[dict] | None:
    """A text's nodes as the page reads them, or None where spans and parents do not agree."""
    by_id = {node.id: node for node in nodes}

    def ancestors(node) -> list:
        found, at = [], by_id.get(node.parent_id)
        while at is not None and len(found) <= len(by_id):
            found.append(at)
            at = by_id.get(at.parent_id)
        return found

    chains = {node.id: ancestors(node) for node in nodes}

    def own_paragraph(node) -> bool:
        """A judgment's numbered paragraph: its body, not a part of a provision."""
        parent = by_id.get(node.parent_id)
        return node.kind == "paragraph" and parent is not None and parent.kind in JUDGMENT

    def sent(node) -> bool:
        if node.end_byte == node.start_byte or node.kind in UNSENT or own_paragraph(node):
            return False
        # A line of the printed table of contents is known by the contents node around it.
        return node.kind != "contents_entry" or not any(a.kind == "contents" for a in chains[node.id])

    going = {node.id for node in nodes if sent(node)}
    ordered = sorted(
        (node for node in nodes if node.id in going),
        key=lambda n: (n.start_byte, -n.end_byte, len(chains[n.id]), n.order, n.id),
    )
    out, open_ = [], []
    for node in ordered:
        while open_ and open_[-1].end_byte <= node.start_byte:
            open_.pop()
        nearest = next((a.id for a in chains[node.id] if a.id in going), None)
        if (open_ and node.end_byte > open_[-1].end_byte) or (open_[-1].id if open_ else None) != nearest:
            return None  # two spans cross, or a node sits in another that is not its ancestor
        open_.append(node)
        if node.kind in INDENTS:
            depth = sum(a.kind in INDENTS and not own_paragraph(a) for a in (node, *chains[node.id]))
            out.append(
                {
                    "kind": node.kind,
                    "locator": node.locator,
                    "start_byte": node.start_byte,
                    "end_byte": node.end_byte,
                    "depth": min(3, depth),
                }
            )
            continue
        full = {
            "id": node.id,
            "kind": node.kind,
            "locator": node.locator,
            "start_byte": node.start_byte,
            "end_byte": node.end_byte,
        }
        for name in ("label", "heading", "cell_states"):
            if value := getattr(node, name, None):
                full[name] = value
        out.append(full)
    return out


def stated(source) -> dict:
    """What the record states about its languages, as the page says it (PRD-10): its own rule where its
    language versions differ, only when it states one, and each language edition's authority, only where
    it states that. Never worked out from the text opened, the record's own language or which texts are
    public. Where they are stated (the evidence) stays on the keyed API: the page does not show it."""
    rule, said = source.language_rule, None
    if rule is not None and rule.status == "stated":
        said = {"rule": rule.rule}
        for name in ("prevails", "provision"):
            if value := getattr(rule, name):
                said[name] = value
    editions: dict[str, dict] = {}
    for edition in source.editions:  # the first of a language, as the keyed API reads them
        editions.setdefault(
            edition.language.casefold(), {"language": edition.language, "authority": edition.authority}
        )
    return {"language_rule": said, "editions": [editions[language] for language in sorted(editions)]}


NOTHING_STATED = {"language_rule": None, "editions": []}


def answer(version, nodes: Sequence, texts: Sequence, matched, missed, notice=None, languages=None) -> dict:
    """The ``reader-1`` answer: ``version`` with its ``nodes``, or no text. ``texts`` are the record's
    public texts' details; ``languages`` is what the record states about them (``stated``), sent only
    with a text, since without one there is no reader to say it in."""
    shown = {"schema": SCHEMA, "modes": ["reading"], "text": None, "texts": listed(texts)}
    if version is None:
        return {**shown, "matched": None, "missed": None, "nodes": [], "notice": notice, **NOTHING_STATED}
    details = version.model_dump(
        mode="json", include={"id", "language", "content_hash", "effective_from", "retrieved_at"}
    )
    return {
        **shown,
        "text": {**details, "bytes": len(version.canonical_text.encode())},
        "matched": matched,
        "missed": missed,
        "canonical_text": version.canonical_text,
        "nodes": reader_nodes(nodes) or [],
        "notice": None,
        **(languages or NOTHING_STATED),
    }


def text_payload(answer: dict) -> bytes:
    """A ``reader-1`` answer as the text route sends it: the bytes MAX_TEXT_BYTES bounds. Publishing
    measures a text with this too (operations.record_page), so what it reports is what the site sends."""
    return json.dumps(answer, ensure_ascii=False, separators=(",", ":")).encode()
