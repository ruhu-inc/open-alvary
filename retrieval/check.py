"""The check operation (RSV-08): before an answer that cites Open Alvary leaves a client, it confirms
each cited part is still public with the same bytes, says when a newer text of the same expression
exists (with a verified corresponding anchor), and gives the part's currentness at a date; asked with a
jurisdiction, also whether the record binds there on that date (api.applicable: bound, not_bound or
unknown, with its basis). A part that is not public now and one that never was are the same answer:
unavailable (DAT-06); only for a keyed caller is a part whose text was public and was withdrawn for a
reason that may be told ``withdrawn`` instead (owner decision, 2026-10-22; changes.feed.Withdrawals).
A part of a text replaced by a corrected reading is not lost to whoever cited it: it answers newer_version
like any other part with a later text, though its own words are no longer served (TXP-04)."""

import hashlib
from collections.abc import Callable
from datetime import UTC, date, datetime

from api import text_index
from api.catalogue import LegacyCatalogue, SourceUnavailable, expression_id
from retrieval.legal_time import Events
from retrieval.pack import dataset_revision
from retrieval.qualifications import Qualifier
from rights.lineage import restrictions
from schema.public import CheckItem, CheckPage, CheckResult, NodeViewRecord, VersionViewRecord


class MappingGap(Exception):
    """A legacy client cannot represent a permitted pin without a verified successor."""

    def __init__(self):
        super().__init__("No verified passage correspondence. Check the original source separately.")


def edition(v):
    return expression_id(v), v.component_role or "main", v.component_key or ""


def verified_path(version, node, nodes):
    """Reject cross-edition, ambiguous, non-provision and invalid or detached ranges."""
    by_id = {n.id: n for n in nodes}
    if by_id.get(node.id) != node or len(nodes) != len(by_id):
        raise MappingGap
    raw = version.canonical_text.encode()
    path = []
    seen = set()
    while True:
        span = raw[node.start_byte : node.end_byte]
        if (
            node.id in seen
            or node.kind in {"contents", "contents_entry", "quotation"}
            or node.source_id != version.source_id
            or node.version_id != version.id
            or node.source_hash != version.content_hash
            or not span
            or node.end_byte > len(raw)
            # Legacy rows predate span hashes. Validate the containing immutable source instead.
            or (node.span_hash is None and hashlib.sha256(raw).hexdigest() != version.content_hash)
            or (node.span_hash is not None and hashlib.sha256(span).hexdigest() != node.span_hash)
            or sum(n.locator == node.locator for n in nodes) != 1
        ):
            raise MappingGap
        try:
            span.decode()
        except UnicodeDecodeError as exc:
            raise MappingGap from exc
        seen.add(node.id)
        # Position among siblings is not identity: a part inserted earlier moves every later one.
        path.append((node.kind, node.locator, node.label, node.heading))
        if not node.parent_id:
            return path
        parent = by_id.get(node.parent_id)
        if not parent or parent.start_byte > node.start_byte or parent.end_byte < node.end_byte:
            raise MappingGap
        node = parent


def counterpart(version, node, nodes, newest, others):
    if edition(version) != edition(newest):
        raise MappingGap
    there = next((n for n in others if n.locator == node.locator), None)
    if not there or verified_path(version, node, nodes) != verified_path(newest, there, others):
        raise MappingGap
    # Reused numbers and even headings are common. Without a reviewed mapping, a
    # structural match alone cannot establish continuity when the wording changed.
    old = version.canonical_text.encode()[node.start_byte : node.end_byte]
    if old != newest.canonical_text.encode()[there.start_byte : there.end_byte]:
        raise MappingGap
    return there


class Checker:
    def __init__(
        self,
        service: LegacyCatalogue,
        *,
        today: date | None = None,
        withdrawn: Callable[[CheckItem], bool] | None = None,
        merged: Callable[[CheckItem], str | None] | None = None,
    ):
        self.service = service
        # For a keyed caller: whether a part that is not public may be told withdrawn.
        self.withdrawn = withdrawn
        # For every caller: the public record a part's record was merged into (D2, 2026-12-06).
        self.merged = merged
        self.today = today or datetime.now(UTC).date()
        self._nodes: dict[str, list[NodeViewRecord]] = {}
        self._spans: dict[str, dict[str, set[tuple[int, int]]]] = {}
        self.jurisdictions: set[str] = set()  # of the parts found, for the plan's admission
        self.served: set[tuple[str, str]] = set()  # (version, content hash) of every text read
        self.events = Events(service.repository.connection)
        self.qualifier = Qualifier(service.repository.connection, service, self.today)
        self._labellers: dict[tuple[str, date], object] = {}

    def _structure(self, version) -> list[NodeViewRecord]:
        if version.id not in self._nodes:
            self._nodes[version.id] = self.service._ordered_nodes(version)
        return self._nodes[version.id]

    def _quoted(self, version, node, span_hash: str) -> bool:
        """Whether ``span_hash`` is the hash of words /retrieve quotes for this node: the node whole, or a
        unit the search index made of it (the words a container holds between its children, a piece of a
        long provision, all without their outer whitespace), or the text's document unit when it rests
        on this node. They are found with the functions that built the index, so the two always agree."""
        raw = version.canonical_text.encode()
        if hashlib.sha256(raw[node.start_byte : node.end_byte]).hexdigest() == span_hash:
            return True
        if version.id not in self._spans:
            nodes = self._structure(version)
            spans: dict[str, set[tuple[int, int]]] = {}
            for unit in text_index.units(version, nodes, None):  # the type moves pinpoints, never bounds
                spans.setdefault(unit.node.id, set()).add((unit.start, unit.end))
            whole = text_index.document_unit(version, nodes)
            if whole.node_id is not None:
                spans.setdefault(whole.node_id, set()).add((whole.start, whole.end))
            self._spans[version.id] = spans
        return any(
            hashlib.sha256(raw[a:b]).hexdigest() == span_hash
            for a, b in self._spans[version.id].get(node.id, ())
        )

    def _locate(self, item: CheckItem):
        """The item's (version, source, node), all public now; None otherwise."""
        try:
            if item.anchor_id is not None:
                row = self.service.repository.node(item.anchor_id)
                if row is None:
                    return None
                node = NodeViewRecord.model_validate(row)
                version, source, _ = self.service.version(node.version_id)
                return version, source, node
            version, source, _ = self.service.version(item.version_id)
        except SourceUnavailable:
            return None
        node = next((n for n in self._structure(version) if n.locator == item.locator), None)
        return (version, source, node) if node is not None else None

    def _applicability(self, item: CheckItem, source):
        """Whether the record binds in the item's jurisdiction on its date (today without one)."""
        if item.jurisdiction is None:
            return None
        key = (item.jurisdiction, item.as_of or self.today)
        if key not in self._labellers:
            self._labellers[key] = self.service.labeller(*key)
        return self._labellers[key].label(source)

    def _newest(self, version, source, lineage) -> object:
        """The latest public text of the same expression that descends from ``version`` (by
        prior_version_id), or ``version`` itself."""
        expression = edition(version)
        _, rights = self.service._require(source.id)
        public = [v for v in self.service._approved(source, rights) if edition(v) == expression]
        children: dict[str, list] = {}
        for candidate in public:
            if candidate.prior_version_id:
                children.setdefault(candidate.prior_version_id, []).append(candidate)
        at, seen = version, {version.id}
        while children.get(at.id):
            following = children[at.id]
            if not lineage.comparison(at.id) or len(following) != 1 or following[0].id in seen:
                raise MappingGap
            nxt = following[0]
            seen.add(nxt.id)
            at = nxt
        return at

    def _replaced(self, item: CheckItem, lineage):
        """For a part of a text that is not public: (that text, its record, the part, the latest public text
        of the same expression that descends from it), when its record is public and there is one. A record
        whose privacy review does not clear its texts has none, and a text published in place of one
        withdrawn for that reason does not descend from it (operations.publish)."""
        repository = self.service.repository
        row = repository.node(item.anchor_id) if item.anchor_id is not None else None
        version_id = row["version_id"] if row else item.version_id
        source_id = repository.version_owner(version_id) if version_id else None
        if source_id is None:
            return None
        try:
            source, rights = self.service._require(source_id)
        except SourceUnavailable:
            return None
        public = {v.id: v for v in self.service._approved(source, rights)}
        texts = {text["id"]: text for text in repository.rows("versions", source_id=source_id)}
        children: dict[str, list[str]] = {}
        if version_id not in texts:
            return None
        scope = edition(VersionViewRecord.model_validate(texts[version_id]))
        for text in texts.values():
            if text.get("prior_version_id") and edition(VersionViewRecord.model_validate(text)) == scope:
                children.setdefault(text["prior_version_id"], []).append(text["id"])
        newest, waiting, seen = None, [version_id], {version_id}
        comparable = True
        while waiting:
            parent = waiting.pop(0)
            following = children.get(parent, [])
            if following and not lineage.reference(parent):
                return None
            if following and not lineage.comparison(parent):
                comparable = False
            if len(following) > 1:
                return None
            for child in following:
                if child not in seen:
                    seen.add(child)
                    waiting.append(child)
                    newest = public.get(child, newest)
        if newest is None:
            return None
        version = VersionViewRecord.model_validate(texts[version_id])
        node = (
            NodeViewRecord.model_validate(row)
            if row
            else next((n for n in self._structure(version) if n.locator == item.locator), None)
        )
        return (version, source, node, newest, comparable) if node is not None else None

    def check(self, items: tuple[CheckItem, ...]) -> CheckPage:
        results = []
        self.lineage = lineage = restrictions()
        for index, item in enumerate(items):
            comparable = True
            located, newest = self._locate(item), None
            original_public = located is not None
            if located is None:
                replaced = self._replaced(item, lineage)
                if replaced is None:
                    kept = self.merged(item) if self.merged is not None else None
                    told = kept is not None or (self.withdrawn is not None and self.withdrawn(item))
                    results.append(CheckResult(index=index, result="withdrawn" if told else "unavailable",
                                               anchor_id=item.anchor_id, version_id=item.version_id,
                                               locator=item.locator,
                                               reason_code="merged" if kept else None,
                                               merged_into=kept))  # fmt: skip
                    continue
                *located, newest, comparable = replaced
            version, source, node = located
            self.jurisdictions.add(source.jurisdiction_id)
            # What is read must still be public when the answer leaves: never the replaced text's words.
            self.served.add(((newest or version).id, (newest or version).content_hash))
            base = {"index": index, "anchor_id": node.id, "version_id": version.id, "locator": node.locator}
            if item.span_hash is not None and not self._quoted(version, node, item.span_hash):
                results.append(CheckResult(result="span_mismatch", **base))
                continue
            within = [n.locator for n in self._structure(version) if node.start_byte <= n.start_byte
                      and n.end_byte <= node.end_byte and n.locator != node.locator]  # fmt: skip
            currentness = self.events.currentness(
                source, version, node.locator, within, item.as_of, self.today, self._structure(version)
            )
            # The words cited: later changes to them the cited text may not include (Phase 2B). The part's
            # status depends on the assessment and its basis.
            changed = self.qualifier.fields(
                source, version, node.locator, within, self._structure(version), item.as_of
            )
            currentness = qualified(currentness, changed)
            base = {**base, **changed}
            applicability = self._applicability(item, source)
            newest = newest or self._newest(version, source, lineage)
            if newest.id == version.id:
                results.append(
                    CheckResult(
                        result="unchanged", currentness=currentness, applicability=applicability, **base
                    )
                )
                continue
            try:
                there = (
                    counterpart(version, node, self._structure(version), newest, self._structure(newest))
                    if comparable
                    else None
                )
            except MappingGap:
                # A readable pin with no verified mapping cannot be expressed by oa-check-1.
                if original_public:
                    raise
                there = None
            self.served.add((newest.id, newest.content_hash))
            results.append(
                CheckResult(
                    result="newer_version",
                    newer_version_id=newest.id,
                    newer_anchor_id=there.id if there else None,
                    same_words=there is not None,
                    currentness=qualified(
                        self.events.currentness(
                            source,
                            newest,
                            node.locator,
                            within,
                            item.as_of,
                            self.today,
                            self._structure(newest),
                        ),
                        changed,
                    ),
                    applicability=applicability,
                    **base,
                )
            )
        return CheckPage(dataset=dataset_revision(self.service.repository.connection), results=tuple(results))


def qualified(currentness, changed: dict):
    """A currentness with the line saying later changes to the words are recorded (Phase 2B)."""
    total = changed.get("unapplied_changes_total")
    if not total:
        return currentness
    line = (
        f"{total} later change{'s' if total > 1 else ''} affecting this passage "
        f"{'are' if total > 1 else 'is'} recorded that the cited text may not include: see unapplied_changes."
    )
    return currentness.model_copy(update={"reasons": (*currentness.reasons, line)})
