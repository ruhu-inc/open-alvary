"""The evidence pack (RSV-07): the router's plans run their arms over the section index, the results
are fused, signalled and diversified (retrieval.ranking), and each selected unit is read from its
public text after the rights check, with its exact words or an excerpt within the byte budget, its
hashes, currentness (retrieval.legal_time), authority inputs, derived links and the explanation of its
position; in an applicable-law answer (api.applicable), also its relation to the jurisdiction asked about.
The same request over the same revisions gives the same pack."""

import hashlib
import os
import re
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from urllib.parse import unquote, urlsplit

from sqlalchemy import text as sql

from api import text_index
from api.applicable import Scope, regional_view, treaty_view
from api.catalogue import (
    InvalidSearch,
    LegacyCatalogue,
    SourceUnavailable,
    edition_authority,
    expression_id,
    select_versions,
)
from retrieval import indexer, links, rerank, router
from retrieval.legal_time import Events
from retrieval.qualifications import Qualifier
from retrieval.ranking import INSTRUMENT_RANK, PROFILE, Candidate, Hit, apply_signals, diversify, fuse
from schema.public import (
    CatalogueMatch,
    EvidenceAuthority,
    EvidenceBytes,
    EvidenceContext,
    EvidenceCoverage,
    EvidenceDefinition,
    EvidenceLinks,
    EvidencePack,
    EvidenceQualification,
    EvidenceQuery,
    EvidenceReference,
    EvidenceRevisions,
    EvidenceUnit,
    NextStep,
    NodeViewRecord,
    RankingExplanation,
    RankingSignal,
)

ARM_LIMIT = 100  # RET-02: at most 100 raw candidates per arm
SEEDS, EXPANDED = 10, 30  # RET-05: at most 10 seeds and 30 added candidates per query
SIDE_LIMIT = 20  # the instrument, definition and document arms
MIN_EXCERPT = 256  # below this many bytes left, no further unit is started
INCLUDE = frozenset({"context", "expansion", "ranking"})
QUALIFYING = ("repealed_by", "superseded_by", "amended_by")


@dataclass(frozen=True)
class Request:
    query: str
    filters: text_index.Filters
    max_units: int = 10
    max_evidence_bytes: int = 49_152
    include: frozenset[str] = INCLUDE
    # An applicable-law scope (scope=applicable, api.applicable): the records it admits, and for a place its
    # country's law, join the filters' jurisdiction; each unit says how it relates to that jurisdiction, and
    # the pack states the widening.
    scope: Scope | None = None


def unit_pages(start: int, end: int, node, nodes) -> tuple[int, int] | None:
    """The first and last page of the original file a span is on: from the parts inside it (a container's
    own pages run to its end, so a Part's heading is only on the page it is printed on), else the page its
    part starts on; None when the text was not read from pages."""
    inside = [n for n in nodes if start <= n.start_byte and n.end_byte <= end and n.page is not None]
    if inside:
        return min(n.page for n in inside), max(n.page_end or n.page for n in inside)
    return (node.page, node.page) if node is not None and node.page is not None else None


def _hit(row, unit: str | None = None) -> Hit:
    m = row._mapping if hasattr(row, "_mapping") else row
    node_kind = m.get("kind") or "document"
    if unit is None:
        unit = "provision" if node_kind in ("section", "article", "paragraph", "definition", "subsection",
                                            "subparagraph", "schedule", "annex", "table", "order") else "container_run"  # fmt: skip
    return Hit(
        version_id=m["version_id"],
        start_byte=m["start_byte"],
        end_byte=m["end_byte"],
        work_id=m["work_id"],
        node_id=m.get("node_id"),
        unit=unit,
        kind=node_kind if unit != "document" else "document",
        locator=m.get("locator") or "document",
        pinpoint=m.get("pinpoint") or None,
        heading=m.get("heading") or None,
        language=m["language"],
        config=m["config"],
        content_hash=m["content_hash"],
        legal_status=m.get("legal_status") or "unknown",
        replaced=bool(m.get("replaced")),
        jurisdiction_id=m.get("jurisdiction_id") or "unknown",
        document_type=m.get("document_type") or "other",
        features={k: round(float(v), 6) for k, v in (m.get("features") or {}).items()},
    )


def dataset_revision(conn) -> str:
    """The change feed's epoch and highest publication revision: every published change moves it."""
    try:
        from changes.feed import Feed

        feed = Feed(conn, None)
        return f"{feed.state()['epoch']}:{feed.high()}"
    except Exception:  # no change log on this deployment (SQLite pilot)
        return "unknown"


_EMBEDDERS: dict[str, object] = {}  # one per profile, kept for the process


class Retriever:
    def __init__(
        self,
        service: LegacyCatalogue,
        *,
        today: date | None = None,
        vector_profile: str | None = None,
        embedder=None,
        reranker=None,
        search_engine=None,
    ):
        self.service = service
        self.conn = service.repository.connection
        self.today = today or datetime.now(UTC).date()
        self.vector_profile = vector_profile or os.environ.get("OPEN_ALVARY_VECTOR_PROFILE")
        self.generation = indexer.active(self.conn, self.vector_profile) if self.vector_profile else None
        self.embedder = embedder
        self.reranker = reranker if reranker is not None else rerank.configured()
        if search_engine is None:
            from retrieval.engine import config_from_env, shared

            configured = config_from_env()
            search_engine = shared(configured) if configured else None
        self.engine = search_engine
        self._loaded: dict[str, tuple | None] = {}
        self._nodes: dict[str, list] = {}
        self._qualifications: dict[str, tuple] = {}
        self.events = Events(self.conn)
        self.qualifier = Qualifier(self.conn, self.service, self.today)
        self._registers: dict[str, object] = {}
        self._shown: dict[str, str | None] = {}  # source → the text the website shows, if one

    # --- reading public texts --------------------------------------------------------------------

    def _public(self, version_id: str):
        if version_id not in self._loaded:
            try:
                self._loaded[version_id] = self.service.version(version_id)
            except SourceUnavailable:
                self._loaded[version_id] = None
        return self._loaded[version_id]

    def _structure(self, version) -> list:
        if version.id not in self._nodes:
            self._nodes[version.id] = self.service._ordered_nodes(version)
        return self._nodes[version.id]

    def _qualified(self, source_id: str) -> tuple:
        if source_id not in self._qualifications:
            page = self.service.relationships(source_id, kinds=list(QUALIFYING), limit=25, current=False)
            self._qualifications[source_id] = tuple(
                EvidenceQualification(
                    kind=item.kind, source_id=item.source_id, title=item.title, citation=item.citation,
                    effective_date=item.effective_date,
                )
                for item in page.items
                if item.verified
            )  # fmt: skip
        return self._qualifications[source_id]

    # --- arms ------------------------------------------------------------------------------------

    def _citation_arm(self, plan: router.Plan, filters) -> list[Hit]:
        provision = plan.citation.provision
        hits = []
        for match in provision.candidates:
            loaded = self._public(match.version_id)
            if loaded is None or not self.service._within(loaded[1], loaded[0], filters):
                continue
            version, source, _ = loaded
            node = next((n for n in self._structure(version) if n.id == match.anchor_id), None)
            if node is None:
                continue
            if node.kind in ("part", "chapter"):
                # "Part V": its heading, then each provision inside it, in order: never the whole Part as
                # one span.
                hits += self._units_within(version, source, node)
                continue
            hits.append(
                Hit(
                    version_id=version.id, start_byte=match.start_byte, end_byte=match.end_byte,
                    work_id=source.id, node_id=node.id, unit="provision", kind=node.kind,
                    locator=node.locator, pinpoint=match.pinpoint, heading=node.heading,
                    language=version.language, config=text_index.config_for(version.language),
                    content_hash=version.content_hash, legal_status=source.legal_status, replaced=False,
                    jurisdiction_id=source.jurisdiction_id, document_type=source.document_type,
                )
            )  # fmt: skip
        return hits

    # --- the link and page routes ------------------------------------------------------------------

    def _link_arm(self, address: str, filters) -> list[Hit]:
        """What an address names: an Open Alvary page or API address of a record (its text chosen as
        the website chooses), a text or a part; else the texts whose official address it is."""
        parsed = urlsplit(address)
        path = re.sub(r"/+$", "", parsed.path)
        hits: list[Hit] = []
        if found := re.fullmatch(r"(?:/api/v1)?/sources/([^/]+)", path):
            source_id = unquote(found.group(1))
            if parsed.fragment:
                hits = self._anchor_hits(unquote(parsed.fragment), filters)
            hits = hits or self._record_hits(source_id, filters)
        elif found := re.fullmatch(r"/api/v1/anchors/([^/]+)", path):
            hits = self._anchor_hits(unquote(found.group(1)), filters)
        elif found := re.fullmatch(r"/api/v1/versions/([^/]+)(?:/text)?", path):
            hits = self._document_hits([unquote(found.group(1))], filters)
        if not hits:
            base = address.split("#", 1)[0]
            forms = {base, base.rstrip("/"), base.rstrip("/") + "/"}
            forms |= {f.replace("http://", "https://", 1) for f in forms} | {
                f.replace("https://", "http://", 1) for f in forms
            }
            versions = self.service.repository.versions_at(sorted(forms))
            hits = self._document_hits([version_id for version_id, _ in versions], filters)
        return hits

    def _anchor_hits(self, anchor_id: str, filters) -> list[Hit]:
        row = self.service.repository.node(anchor_id)
        if row is None:
            return []
        node = NodeViewRecord.model_validate(row)
        loaded = self._public(node.version_id)
        if loaded is None or not self.service._within(loaded[1], loaded[0], filters):
            return []
        version, source, _ = loaded
        nodes = self._structure(version)
        node = next((n for n in nodes if n.id == node.id), None)
        if node is None or node.kind in ("document", "contents", "contents_entry"):
            return self._document_hits([version.id], filters) if node is not None else []
        if node.kind in ("part", "chapter"):
            return self._units_within(version, source, node)
        match = self.service._match(node, version, source, {n.id: n for n in nodes})
        return [self._node_hit(version, source, node, match.start_byte, match.end_byte, match.pinpoint)]

    def _record_hits(self, source_id: str, filters) -> list[Hit]:
        pairs = self.service._public({source_id})
        if source_id not in pairs:
            return []
        source, rights = pairs[source_id]
        _, chosen = select_versions(
            list(self.service._approved(source, rights)), filters.as_of, filters.language
        )
        return self._document_hits([v.id for v in chosen], filters)

    def _document_hits(self, version_ids: list[str], filters) -> list[Hit]:
        hits = []
        for version_id in version_ids:
            loaded = self._public(version_id)
            if loaded is None or not self.service._within(loaded[1], loaded[0], filters):
                continue
            version, source, _ = loaded
            whole = text_index.document_unit(version, self._structure(version))
            if whole.end > whole.start:
                hit = self._node_hit(version, source, None, whole.start, whole.end, None)
                hits.append(
                    replace(hit, unit="document", node_id=whole.node_id, kind="document", locator="document")
                )
        return hits

    def _page_arm(self, plan: router.Plan, filters) -> list[Hit]:
        """The provisions on a page of the original file of the one work the query names (or the record
        the request is limited to), in document order, from the text the date and language choose."""
        work = next(iter(plan.works), None) or filters.source_id
        pairs = self.service._public({work}) if work else {}
        if work not in pairs:
            return []
        source, rights = pairs[work]
        _, chosen = select_versions(
            list(self.service._approved(source, rights)), filters.as_of, filters.language
        )
        hits = []
        for version in chosen:
            if not self.service._within(source, version, filters):
                continue
            nodes = self._structure(version)
            for unit in text_index.units(version, nodes, source.document_type):
                pages = unit_pages(unit.start, unit.end, unit.node, nodes)
                if pages and pages[0] <= plan.page <= pages[1]:
                    hits.append(
                        self._node_hit(version, source, unit.node, unit.start, unit.end, unit.pinpoint)
                    )
        return hits[:SIDE_LIMIT]

    def _node_hit(self, version, source, node, start: int, end: int, pinpoint: str | None) -> Hit:
        return _hit(
            {
                "version_id": version.id, "start_byte": start, "end_byte": end, "work_id": source.id,
                "node_id": node.id if node else None, "kind": node.kind if node else "document",
                "locator": node.locator if node else "document", "pinpoint": pinpoint,
                "heading": node.heading if node else None, "language": version.language,
                "config": text_index.config_for(version.language), "content_hash": version.content_hash,
                "legal_status": source.legal_status, "replaced": False, "jurisdiction_id": source.jurisdiction_id,
                "document_type": source.document_type,
            }
        )  # fmt: skip

    def _units_within(self, version, source, container) -> list[Hit]:
        """The section index's units inside a Part or Chapter, in document order (at most SIDE_LIMIT)."""
        units = text_index.units(version, self._structure(version), source.document_type)
        inside = [u for u in units if container.start_byte <= u.start < container.end_byte][:SIDE_LIMIT]
        return [self._node_hit(version, source, u.node, u.start, u.end, u.pinpoint) for u in inside]

    def _documents_of(self, works, filters) -> list[Hit]:
        table = text_index._documents(self.conn)
        if table is None or not works:
            return []
        where, params = replace(filters, kinds=(), source_id=None, version_id=None).where()
        rows = self.conn.execute(
            sql(
                f"SELECT u.version_id, u.work_id, u.start_byte, u.end_byte, u.node_id, u.language, u.config,"
                f" u.content_hash, u.legal_status, u.replaced, u.jurisdiction_id, u.document_type"
                f" FROM {table} u WHERE u.work_id = ANY(:works) AND {where}"
                " ORDER BY u.replaced, u.version_id"
            ),
            params | {"works": sorted(works)},
        ).all()
        return [_hit(r, "document") for r in rows]

    def _definitions(self, term: str, rows) -> list[Hit]:
        """The definition nodes of ``term`` inside the units that match it, in the units' order: a
        section is one unit, so the definition is found within it and returned as its own span."""
        hits, wanted = [], term.casefold()
        for row in rows:
            loaded = self._public(row.version_id)
            if loaded is None or loaded[0].content_hash != row.content_hash:
                continue
            version, source, _ = loaded
            nodes = self._structure(version)
            by_id = {n.id: n for n in nodes}
            for defined, node in links.definitions(version.canonical_text.encode(), nodes):
                if defined.casefold() != wanted or not row.start_byte <= node.start_byte < row.end_byte:
                    continue
                hits.append(
                    Hit(
                        version_id=version.id, start_byte=node.start_byte, end_byte=node.end_byte,
                        work_id=source.id, node_id=node.id, unit="provision", kind=node.kind,
                        locator=node.locator, pinpoint=self.service._pinpoint(node, source.document_type, by_id),
                        heading=node.heading, language=version.language, config=row.config,
                        content_hash=version.content_hash, legal_status=row.legal_status,
                        replaced=bool(row.replaced), jurisdiction_id=source.jurisdiction_id,
                        document_type=source.document_type,
                    )
                )  # fmt: skip
        return hits

    def _arms(self, query: str, plan: router.Plan, filters) -> tuple[dict[str, list[Hit]], list[str], int]:
        arms: dict[str, list[Hit]] = {}
        degraded: list[str] = []
        if "link" in plan.routes:
            arms["link"] = self._link_arm(plan.link, filters)
            return arms, degraded, 0
        if "page" in plan.routes:
            arms["page"] = self._page_arm(plan, filters)
        if "citation" in plan.routes:
            arms["citation"] = self._citation_arm(plan, filters)
        if "instrument" in plan.routes:
            hits = self._documents_of(plan.works, filters)
            words = plan.residual or query
            for work_id in sorted(plan.works):
                found = text_index.search(
                    self.conn, words, replace(filters, source_id=work_id), limit=SIDE_LIMIT, offset=0
                )
                hits += [_hit(r) for r in found.rows]
            arms["instrument"] = hits
        if "definition" in plan.routes:
            scoped = filters if len(plan.works) != 1 else replace(filters, source_id=next(iter(plan.works)))
            found = text_index.search(self.conn, plan.term, scoped, limit=SIDE_LIMIT, offset=0)
            arms["definition"] = self._definitions(plan.term, found.rows)
        total = 0
        if "topic" in plan.routes and self.engine is not None:
            # The same arms as the system of record's below, with the same words.
            terms = text_index.query_terms(self.conn, query)
            try:
                found = self.engine.lexical(terms, filters, ARM_LIMIT)
                arms["lexical"], total = self._rechecked([_hit(r) for r in found], filters), found.total
                if found.total < SIDE_LIMIT and "citation" not in plan.routes:
                    relaxed = self.engine.lexical(terms, filters, ARM_LIMIT, every=False)
                    arms["lexical_any"] = self._rechecked([_hit(r) for r in relaxed], filters)
                arms["document"] = self._rechecked(
                    [
                        _hit(r, "document")
                        for r in self.engine.lexical(terms, filters, SIDE_LIMIT, unit_kind="document")
                    ],
                    replace(filters, kinds=()),
                )
            except Exception:  # the system of record's own search carries the request
                degraded.append("engine:unavailable")
                for arm in ("lexical", "lexical_any", "document"):
                    arms.pop(arm, None)
                total = 0
                self.engine = None
        if "topic" in plan.routes and "lexical" not in arms:
            found = text_index.search(self.conn, query, filters, limit=ARM_LIMIT, offset=0)
            if found.state in ("unavailable", "building", "timeout"):
                degraded.append(f"lexical:{found.state}")
            arms["lexical"] = [_hit(r) for r in found.rows]
            total = found.total
            if found.state == "ok" and found.total < SIDE_LIMIT and "citation" not in plan.routes:
                # A question written as a sentence rarely has every word in one provision: units with
                # any of its words form a second arm, so units with all of them still rank first.
                relaxed = text_index.search(
                    self.conn, query, filters, limit=ARM_LIMIT, offset=0, any_terms=True
                )
                arms["lexical_any"] = [_hit(r) for r in relaxed.rows]
            documents = text_index.search_documents(self.conn, query, filters, limit=SIDE_LIMIT)
            arms["document"] = [_hit(r, "document") for r in documents.rows]
        if "topic" in plan.routes and "citation" not in plan.routes:
            # A resolved citation is the answer: like the any-word arm, meaning adds only the text the
            # citation's title shares with everything else in the law.
            dense = self._dense(query, filters, degraded)
            if dense is not None:
                arms["dense"] = dense
        return arms, degraded, total

    def _rechecked(self, hits: list[Hit], filters) -> list[Hit]:
        """The engine's hits as the system of record has them now (RSV-04): a hit whose text no longer
        meets the request's filters in PostgreSQL is dropped, and each kept one takes its status, its
        "replaced by a later text", its jurisdiction and its type from PostgreSQL, never the engine's
        copy, which is only as fresh as the projector's last sync. The filters are the section index's
        own SQL (api.text_index.Filters.where), so both apply one meaning to language, years and dates.
        Done per arm, before fusion, so the per-text caps count only what may be served."""
        if not hits:
            return hits
        units, _ = text_index._tables(self.conn)
        where, params = filters.where()
        rows = self.conn.execute(
            sql(
                f"SELECT DISTINCT ON (u.version_id) u.version_id, u.legal_status, u.replaced, u.jurisdiction_id,"
                f" u.document_type FROM {units} u WHERE u.version_id = ANY(:r_versions) AND {where}"
                " ORDER BY u.version_id"
            ),
            params | {"r_versions": sorted({h.version_id for h in hits})},
        ).mappings()
        now = {r["version_id"]: r for r in rows}
        return [
            replace(
                hit,
                legal_status=now[hit.version_id]["legal_status"] or "unknown",
                replaced=bool(now[hit.version_id]["replaced"]),
                jurisdiction_id=now[hit.version_id]["jurisdiction_id"] or "unknown",
                document_type=now[hit.version_id]["document_type"] or "other",
            )
            for hit in hits
            if hit.version_id in now
        ]

    def _dense(self, query: str, filters, degraded: list[str]) -> list[Hit] | None:
        """The dense arm over the active generation (RSV-04); None (with the reason in ``degraded``) when
        no profile is configured or active, or the embedder or search fails."""
        if not self.vector_profile:
            degraded.append("dense:not_configured")
            return None
        if self.generation is None:
            degraded.append("dense:not_active")
            return None
        from retrieval.vectors import Profile, embedder_for

        profile = Profile.from_dict(self.generation["profile"])
        try:
            embedder = self.embedder or _EMBEDDERS.setdefault(profile.id, embedder_for(profile))
            [vector] = embedder.embed([query], query=True)
            if self.generation["backend"] == "vespa":
                if self.engine is None:
                    raise LookupError("the engine holding this generation is unavailable")
                return self._rechecked(
                    [
                        _hit(r)
                        for r in self.engine.dense(
                            vector, self.generation["vectors_table"], filters, ARM_LIMIT
                        )
                    ],
                    filters,
                )
            units, _ = text_index._tables(self.conn)
            where, params = filters.where()
            with self.conn.begin_nested():
                found = indexer.store_for(self.conn, self.generation).search(
                    units, where, params, vector, ARM_LIMIT
                )
        except Exception:  # the lexical arms carry the request; the pack says the dense arm did not run
            degraded.append("dense:unavailable")
            return None
        return [_hit(row) for row, _distance in found]

    def _register(self, jurisdiction: str):
        from api.courts import load

        if jurisdiction not in self._registers:
            try:
                self._registers[jurisdiction] = load(jurisdiction)
            except ValueError:
                self._registers[jurisdiction] = None
        return self._registers[jurisdiction]

    def _courts(self, candidates: list[Candidate], filters) -> None:
        """Each decision's court relation to the jurisdiction asked about (CPR-04): its own jurisdiction's
        when the query names none or several, on ``as_of`` or today. The court is the record's issuing
        authority; a regional or continental court's register answers for a member state's courts. A
        request states no subject matter, so a relation limited to one (``prevails_on_matter`` always is)
        is never the answer here: it shows in ``court.bears_on`` and never raises a decision's rank."""
        from api.courts import answering, evidence_court, relation

        on = filters.as_of or self.today
        for candidate in candidates:
            if candidate.hit.document_type != "judgment":
                continue
            loaded = self._public(candidate.hit.version_id)
            if loaded is None:
                continue
            source = loaded[1]
            asked = (
                filters.jurisdictions[0]
                if filters.jurisdictions and len(filters.jurisdictions) == 1
                else None
            )
            asked = asked or source.jurisdiction_id
            court = source.authority_id
            register = answering(court, source.jurisdiction_id, asked, self._register, on)
            if register is None:
                candidate.court_relation = "unknown"
                continue
            candidate.court_relation = relation(register, court, asked, on=on)
            candidate.court = evidence_court(register, court, on)

    def _expand(self, fused: list[Candidate], filters) -> list[Candidate]:
        """RSV-06 with a reranker: the provisions of the same text that the first seeds refer to by number
        join the pool (at most EXPANDED), marked ``expanded_from``; the reranker then scores them with
        the rest. Without a reranker, references stay context only."""
        held = {c.key for c in fused}
        added: list[Candidate] = []
        for seed in fused[:SEEDS]:
            loaded = self._public(seed.hit.version_id)
            if loaded is None or seed.hit.unit == "document":
                continue
            version, source, _ = loaded
            if not self.service._within(source, version, filters):
                continue
            nodes = self._structure(version)
            by_locator = {n.locator: n for n in nodes}
            by_id = {n.id: n for n in nodes}
            words = version.canonical_text.encode()[seed.hit.start_byte : seed.hit.end_byte].decode()
            for _shown, node in links.references(words, by_locator, seed.hit.locator):
                hit = Hit(
                    version_id=version.id, start_byte=node.start_byte, end_byte=node.end_byte,
                    work_id=source.id, node_id=node.id, unit="provision", kind=node.kind, locator=node.locator,
                    pinpoint=self.service._pinpoint(node, source.document_type, by_id), heading=node.heading,
                    language=version.language, config=seed.hit.config, content_hash=version.content_hash,
                    legal_status=source.legal_status, replaced=seed.hit.replaced,
                    jurisdiction_id=source.jurisdiction_id, document_type=source.document_type,
                )  # fmt: skip
                candidate = Candidate(hit, arms={"expansion": len(added) + 1})
                if candidate.key in held:
                    continue
                held.add(candidate.key)
                candidate.expanded_from = seed.hit.node_id
                added.append(candidate)
                if len(added) >= EXPANDED:
                    return added
        return added

    def _rerank(
        self, query: str, candidates: list[Candidate], degraded: list[str], keep: list[Candidate] = ()
    ) -> None:
        """Score the first fused candidates (and any expansion) with the reranker (RSV-05); on failure the
        fused order stands."""
        if self.reranker is None:
            degraded.append("reranker:not_configured")
            return
        kept = {c.key for c in keep}
        first = [c for c in candidates if c.key not in kept][: rerank.MAX_CANDIDATES - len(keep)]
        pool = [c for c in [*first, *keep] if self._public(c.hit.version_id)]
        terms = {
            w.casefold() for words in text_index.query_terms(self.conn, query).values() for w in words.split()
        }
        owners, texts = [], []
        for n, candidate in enumerate(pool):
            words = (
                self._public(candidate.hit.version_id)[0]
                .canonical_text.encode()[candidate.hit.start_byte : candidate.hit.end_byte]
                .decode()
            )
            for passage in rerank.passages(words, terms):
                owners.append(n)
                texts.append(passage)
        try:
            scores = self.reranker.scores(query, texts) if texts else []
        except Exception:
            degraded.append("reranker:unavailable")
            return
        for n, score in zip(owners, scores, strict=True):
            pool[n].rerank_score = max(score, pool[n].rerank_score or 0.0)

    @staticmethod
    def _supported(candidates: list[Candidate]) -> list[Candidate]:
        """Weak matches (found only by meaning or by some of the query's words) are evidence when the
        reranker scores them at least SUPPORT_FLOOR; when it ran, a weak match it did not score (below
        the candidates it scores) is not. Without a reranker, a unit found only by meaning is evidence
        when the query's words found something too. Nearest neighbours and single shared words always
        exist, so without this the pack would never say that nothing answers (RSV-07)."""
        worded = any(set(c.arms) - {"dense"} for c in candidates)
        reranked = any(c.rerank_score is not None for c in candidates)

        def kept(c: Candidate) -> bool:
            if not set(c.arms) <= rerank.WEAK_ARMS:
                return True
            if c.rerank_score is not None:
                return c.rerank_score >= rerank.SUPPORT_FLOOR
            return not reranked and (set(c.arms) != {"dense"} or worded)

        return [c for c in candidates if kept(c)]

    # --- the pack --------------------------------------------------------------------------------

    def retrieve(self, request: Request) -> EvidencePack:
        query = " ".join(request.query.split())
        if not query:
            raise InvalidSearch("Search term must not be blank")
        if not 1 <= request.max_units <= 25 or not 4_096 <= request.max_evidence_bytes <= 262_144:
            raise InvalidSearch("Invalid evidence bounds")
        filters = request.filters
        if request.scope is not None:
            filters = request.scope.widen(filters)
        citation = self.service.citations(
            query, as_of=filters.as_of, language=filters.language, within=filters.source_id
        )
        if citation.matches and any(not filters.admits(m.jurisdiction_id, m.id) for m in citation.matches):
            citation = None
        works = text_index.named_works(self.conn, query, filters)
        # Planned and assessed for the jurisdictions asked: a place's country added by its scope makes the
        # search no comparison.
        asked = request.filters
        plan = router.plan(
            query, citation=citation, works=works, as_of=filters.as_of, jurisdictions=asked.jurisdictions,
            within=filters.source_id,
        )  # fmt: skip
        arms, degraded, _ = self._arms(query, plan, filters)
        fused = fuse(arms)
        # A link or a page asks for one place: what it refers to stays out (RSV-06).
        exact = "link" in plan.routes or "page" in plan.routes
        expanded = (
            self._expand(fused, filters)
            if self.reranker is not None and "expansion" in request.include and not exact
            else []
        )
        fused += expanded
        self._courts(fused, asked)
        self._rerank(query, fused, degraded, keep=expanded)
        candidates = apply_signals(self._supported(fused), set(works))
        scoped = "citation" in plan.routes or len(works) == 1 or bool(filters.source_id or filters.version_id)
        candidates = diversify(candidates, scoped=scoped, comparative=plan.comparative)
        evidence, used, sent, omitted, notices = self._assemble(query, candidates, plan, request)

        searched = (
            text_index.scope(self.conn, filters)
            if text_index.available(self.conn)
            else text_index.Scope(0, 0, ())
        )
        records = self.service._scope_records(filters)
        if degraded and not evidence:
            status = "degraded"
        elif searched.texts == 0:
            status = "unsupported_scope"
        elif not evidence:
            status = "no_result"
        else:
            status = "results"
        catalogue, next_steps = self._catalogue(query, citation, status, filters, request.scope)
        if citation and citation.provision and citation.provision.status == "ambiguous":
            next_steps.append(
                NextStep(
                    kind="ambiguous_citation",
                    detail=f"The citation names {len(citation.provision.candidates)} parts; each is in the evidence or "
                    "listed here. Choose with as_of or language.",
                    candidates=tuple(c.anchor_id for c in citation.provision.candidates),
                )
            )
        # The engine analyses each config as the section index does (retrieval.engine.LOCALES), so the
        # notice holds whichever of them answered.
        notices += text_index.word_for_word(searched.languages)
        return EvidencePack(
            status=status,
            query=EvidenceQuery(
                text=query,
                routes=plan.routes,
                filters=self._filters(request.filters, request.scope),
                as_of=filters.as_of,
            ),
            revisions=EvidenceRevisions(
                dataset=dataset_revision(self.conn),
                router=router.ROUTER,
                ranking=PROFILE,
                analyzer=text_index.ANALYZER,
                engine="vespa" if self.engine is not None else None,
                vector=f"{self.generation['profile_id']}@{self.generation['generation_id']}"
                if self.generation
                else None,
                reranker=self.reranker.profile if self.reranker is not None else None,
            ),
            coverage=EvidenceCoverage(
                records_in_scope=records,
                records_with_text=searched.records,
                texts_searched=searched.texts,
                dense_coverage=self._dense_coverage(filters),
                degraded=tuple(dict.fromkeys(degraded)),
                incomplete_evidence=omitted > 0,
                omitted_units=omitted,
                notices=tuple(notices),
            ),
            evidence=tuple(evidence),
            catalogue=tuple(catalogue),
            next_steps=tuple(next_steps),
            bytes=EvidenceBytes(unique=used, transmitted=sent, budget=request.max_evidence_bytes),
            applicability=request.scope.statement if request.scope is not None else None,
        )

    def _dense_coverage(self, filters) -> float | None:
        """The share of texts in scope whose vectors are in the active generation."""
        if self.generation is None or not text_index.available(self.conn):
            return None
        units, _ = text_index._tables(self.conn)
        where, params = filters.where()
        row = self.conn.execute(
            sql(
                f"SELECT count(DISTINCT u.version_id) AS texts, count(DISTINCT u.version_id) FILTER"
                f" (WHERE j.state = 'done') AS done FROM {units} u LEFT JOIN {indexer._t(self.conn, 'index_job')} j"
                f" ON j.version_id = u.version_id AND j.generation_id = :g WHERE {where}"
            ),
            params | {"g": self.generation["generation_id"]},
        ).one()
        return round(row.done / row.texts, 4) if row.texts else None

    @staticmethod
    def _filters(filters: text_index.Filters, scope: Scope | None = None) -> dict:
        """The filters as the caller gave them (or the plan set them): an applicable-law scope is shown as
        asked for, and the widening it applied is stated in the pack's ``applicability`` (RSV-03)."""
        shown = {
            "jurisdictions": list(filters.jurisdictions) if filters.jurisdictions is not None else None,
            "language": filters.language,
            "document_types": list(filters.types) or None,
            "legal_status": list(filters.statuses) or None,
            "year_from": filters.year_from,
            "year_to": filters.year_to,
            "source_id": filters.source_id,
            "version_id": filters.version_id,
            "scope": "applicable" if scope is not None else None,
        }
        return {k: v for k, v in shown.items() if v is not None}

    def _catalogue(
        self, query, citation, status, filters, scope: Scope | None = None
    ) -> tuple[list[CatalogueMatch], list[NextStep]]:
        matches = [m for m in (citation.matches if citation else ()) if not m.has_full_text]
        if status != "results" and not matches:
            jurisdiction = None if filters.jurisdictions is None else set(filters.jurisdictions)
            if scope is not None:
                # The scope's records are looked for in their own jurisdictions, then kept by the scope.
                jurisdiction |= scope.jurisdictions
            try:
                matches = [
                    m
                    for m in self.service.search(
                        query[:200],
                        jurisdiction=jurisdiction,
                        limit=5 if scope is None else 25,
                        access="metadata",
                    ).items
                    if filters.admits(m.jurisdiction_id, m.id)
                ]
            except InvalidSearch:
                matches = []
        found = [
            CatalogueMatch(
                source_id=m.id, title=m.title, citation=m.citation, jurisdiction_id=m.jurisdiction_id,
                document_type=m.document_type, official_url=str(m.canonical_url),
            )
            for m in matches[:5]
        ]  # fmt: skip
        steps = []
        if found:
            steps.append(
                NextStep(
                    kind="metadata_only",
                    detail="These records match but have no published text yet: their official links are given, "
                    "never their words.",
                    candidates=tuple(m.source_id for m in found),
                )
            )
        return found, steps

    def _assemble(self, query, candidates: list[Candidate], plan, request: Request):
        evidence: list[EvidenceUnit] = []
        spans_used: set[tuple] = set()
        used = sent = omitted = 0
        notices: list[str] = []
        budget = request.max_evidence_bytes
        skipped = 0
        for candidate in candidates:
            if len(evidence) >= request.max_units:
                break
            hit = candidate.hit
            loaded = self._public(hit.version_id)
            if (
                loaded is None
                or loaded[0].content_hash != hit.content_hash
                or not self.service.repository.structural_match(loaded[0], hit.node_id)
            ):
                skipped += 1
                continue
            version, source, rights = loaded
            raw = version.canonical_text.encode()
            span = raw[hit.start_byte : hit.end_byte]
            left = budget - used
            if left < MIN_EXCERPT:
                omitted += 1
                continue
            complete = len(span) <= left
            if complete:
                start, end = hit.start_byte, hit.end_byte
            else:
                start, end = self._excerpt(query, hit, span, left)
            words = raw[start:end].decode("utf-8")
            if (version.id, start, end) not in spans_used:
                spans_used.add((version.id, start, end))
                used += end - start
            sent += end - start
            nodes = self._structure(version)
            by_id = {n.id: n for n in nodes}
            context = None
            if "context" in request.include or "expansion" in request.include:
                context, extra_unique, extra_sent = self._context(
                    candidate,
                    source.id,
                    version,
                    raw,
                    nodes,
                    by_id,
                    words,
                    spans_used,
                    request,
                    budget - used,
                )
                used += extra_unique
                sent += extra_sent
            authority, stated = edition_authority(source, version.language)
            changed = self.qualifier.fields(
                source, version, hit.locator, inner(nodes, hit), nodes, plan.as_of
            )
            evidence.append(
                EvidenceUnit(
                    anchor_id=hit.node_id or version.id,
                    source_id=source.id,
                    version_id=version.id,
                    expression_id=expression_id(version),
                    expression_authority=authority,
                    expression_authority_evidence=stated,
                    unit=hit.unit,
                    kind=hit.kind,
                    locator=hit.locator,
                    pinpoint=hit.pinpoint,
                    heading=hit.heading,
                    citation=f"{source.citation}, {hit.pinpoint}" if hit.pinpoint else source.citation,
                    title=source.title,
                    language=version.language,
                    jurisdiction_id=source.jurisdiction_id,
                    document_type=source.document_type,
                    official_url=str(version.canonical_url),
                    retrieved_at=version.retrieved_at,
                    original_sha256=version.raw_hash,
                    **self._pages(hit, nodes, by_id),
                    links=self._links(source, rights, version, hit),
                    text=words,
                    text_start_byte=start,
                    text_end_byte=end,
                    complete=complete,
                    start_byte=hit.start_byte,
                    end_byte=hit.end_byte,
                    span_hash=hashlib.sha256(span).hexdigest(),
                    content_hash=version.content_hash,
                    licence=rights.licence,
                    attribution_required=rights.attribution_required,
                    attribution_text=rights.attribution_text,
                    currentness=self.events.currentness(
                        source, version, hit.locator, inner(nodes, hit), plan.as_of, self.today, nodes
                    ),
                    authority=EvidenceAuthority(
                        document_type=source.document_type,
                        instrument_rank=INSTRUMENT_RANK.get(source.document_type),
                        court_relation=(candidate.court_relation or "unknown")
                        if source.document_type == "judgment"
                        else "not_applicable",
                        court=candidate.court if source.document_type == "judgment" else None,
                    ),
                    regional=regional_view(source),
                    treaty=treaty_view(source, self.service._acts, parties=False),
                    applicability=request.scope.label(source) if request.scope is not None else None,
                    ranking=self._explain(candidate, plan, len(evidence) + 1)
                    if "ranking" in request.include
                    else None,
                    context=context,
                    warnings=self._warnings(hit, complete) + changed_warning(changed),
                    **changed,
                )
            )
        if skipped:
            notices.append(f"{skipped} units were left out: their text stopped being public while this ran.")
        if omitted:
            notices.append(
                f"{omitted} further units did not fit max_evidence_bytes ({budget:,}); raise it or narrow the query."
            )
        return evidence, used, sent, omitted, notices

    @staticmethod
    def _pages(hit: Hit, nodes, by_id) -> dict:
        """The pages of the original file a unit is on; nothing when the text was not read from pages."""
        found = unit_pages(hit.start_byte, hit.end_byte, by_id.get(hit.node_id), nodes)
        return {"page_start": found[0], "page_end": found[1]} if found else {}

    def _links(self, source, rights, version, hit: Hit) -> EvidenceLinks:
        """Where to read a unit: the website shows a record's one text in force when there is one, so
        the unit's anchor is added there only for that text; the API's anchor is always this text's."""
        if source.id not in self._shown:
            selection, _ = select_versions(list(self.service._approved(source, rights)))
            self._shown[source.id] = selection.version_id if selection.status == "selected" else None
        site = os.environ.get("ALVARY_SITE_ORIGIN", "https://open.alvary.ai").rstrip("/")
        api = os.environ.get("ALVARY_API_ORIGIN", "https://api.open.alvary.ai").rstrip("/") + "/api/v1"
        page = f"{site}/sources/{source.id}"
        part = hit.node_id if hit.unit != "document" else None
        return EvidenceLinks(
            web=f"{page}#{part}" if part and self._shown[source.id] == version.id else page,
            api=f"{api}/anchors/{part}" if part else f"{api}/sources/{source.id}",
            text=f"{api}/versions/{version.id}/text",
        )

    def _excerpt(self, query, hit: Hit, span: bytes, left: int) -> tuple[int, int]:
        """The unit's best fragment for the query (its exact bytes), widened to whole sentences while
        it fits; or its opening words."""
        words = span.decode("utf-8")
        [head] = text_index.headlines(self.conn, query, [(hit.config, words)])
        _, start, end, _ = text_index.place(words, head, hit.start_byte)
        raw_start, raw_end = start - hit.start_byte, end - hit.start_byte
        while raw_end - raw_start > left and raw_end > raw_start:
            raw_end = span.rfind(b" ", raw_start, raw_end - 1)
            if raw_end <= raw_start:
                raw_end = raw_start
        for stop in (b". ", b".\n", b"\n\n"):
            later = span.find(stop, raw_end)
            if later != -1 and later + 1 - raw_start <= left:
                raw_end = later + 1
                break
        while raw_end < len(span) and span[raw_end] & 0xC0 == 0x80:
            raw_end -= 1
        return hit.start_byte + raw_start, hit.start_byte + max(raw_start, raw_end)

    def _context(self, candidate, source_id, version, raw, nodes, by_id, words, spans_used, request, left):
        hit = candidate.hit
        node = by_id.get(hit.node_id)
        chain, at = [], node
        while at is not None and len(chain) < 64:
            if at.kind != "document" and (at.label or at.heading):
                chain.append(" ".join(filter(None, (at.label, at.heading))))
            at = by_id.get(at.parent_id)
        definitions, references = (), ()
        unique = sent = 0
        if "expansion" in request.include and hit.unit != "document":
            own = {hit.node_id} if hit.node_id else set()
            found = []
            for term, defined in links.in_scope(words, links.definitions(raw, nodes), own):
                size = defined.end_byte - defined.start_byte
                fresh = (version.id, defined.start_byte, defined.end_byte) not in spans_used
                if fresh and size > left - unique:
                    continue
                if fresh:
                    spans_used.add((version.id, defined.start_byte, defined.end_byte))
                    unique += size
                sent += size
                body = raw[defined.start_byte : defined.end_byte]
                found.append(
                    EvidenceDefinition(
                        term=term, anchor_id=defined.id, locator=defined.locator, text=body.decode("utf-8"),
                        start_byte=defined.start_byte, end_byte=defined.end_byte,
                        span_hash=hashlib.sha256(body).hexdigest(),
                    )
                )  # fmt: skip
            definitions = tuple(found)
            by_locator = {n.locator: n for n in nodes}
            references = tuple(
                EvidenceReference(pinpoint=shown, anchor_id=target.id, locator=target.locator)
                for shown, target in links.references(words, by_locator, hit.locator)
            )
        context = EvidenceContext(
            heading_path=tuple(reversed(chain)) if "context" in request.include else (),
            definitions=definitions,
            references=references,
            qualifications=self._qualified(source_id) if "context" in request.include else (),
            also_in=tuple(candidate.also_in),
            expanded_from=candidate.expanded_from,
        )
        return context, unique, sent

    @staticmethod
    def _explain(candidate: Candidate, plan, position: int) -> RankingExplanation:
        return RankingExplanation(
            position=position,
            router=router.ROUTER,
            routes=plan.routes,
            profile=PROFILE,
            arms=dict(candidate.arms),
            fused_score=round(candidate.fused, 8),
            features=candidate.features or None,
            rerank_score=round(candidate.rerank_score, 6) if candidate.rerank_score is not None else None,
            band=candidate.band,
            signals=tuple(RankingSignal(name=n, value=v, effect=e) for n, v, e in candidate.signals),
            diversification=tuple(candidate.diversification),
        )

    @staticmethod
    def _warnings(hit: Hit, complete: bool) -> tuple[str, ...]:
        found = []
        if not complete:
            found.append("excerpt: the unit is longer than the bytes left; read it whole from its anchor.")
        if hit.unit == "document":
            found.append("document unit: evidence of which instrument is relevant, never of a provision.")
        if hit.replaced:
            found.append("A later published text of this record replaces this one.")
        return tuple(found)


def changed_warning(changed: dict) -> tuple[str, ...]:
    """The warning a unit carries when later changes to its words are recorded (Phase 2B)."""
    total = changed.get("unapplied_changes_total")
    if not total:
        return ()
    first = changed["unapplied_changes"][0].statement
    more = f" {total - 1} more in unapplied_changes." if total > 1 else ""
    return (f"Words may not be current: {first}{more}",)


def inner(nodes, hit: Hit) -> list[str]:
    """The locators of the parts inside a unit's span (its own excluded)."""
    return [
        n.locator
        for n in nodes
        if hit.start_byte <= n.start_byte and n.end_byte <= hit.end_byte and n.locator != hit.locator
    ]
