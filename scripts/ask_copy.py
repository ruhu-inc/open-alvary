"""A copy of the published texts for trying the assistant on this computer (scripts.ask_local).

    .venv/bin/python -m scripts.ask_copy fetch            reads the public pages of the live site
    DATABASE_URL=... .venv/bin/python -m scripts.ask_copy load      saves them in a local database

It holds only what anyone may read on the website: no account, no unpublished text and nothing from a
backup. ``fetch`` keeps each answer under private-staging/ask-local/copy and asks for it once, at four
a second (the site allows an address 300 a minute), so it can be stopped and run again; ``--again`` starts afresh. ``load`` goes through the catalogue's own save,
which checks each text against its published hash and builds the search index.

A copy, not a mirror: the page leaves out the parts that hold definitions and quotations, so the local search
has no unit for a single definition."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

import httpx
from sqlalchemy import text
from sqlalchemy.engine import make_url

from api.store import Store, engine_for
from changes.record import namespace
from rights.policy import served_by_hash
from schema.models import Corpus

HOME = Path(__file__).resolve().parent.parent / "private-staging" / "ask-local" / "copy"
SITE = "https://open.alvary.ai/site/v1"
LISTED = 400  # the site's lists stop at 25 pages of 20: a longer one is asked for year by year
LINKS = {"amends", "repeals", "supersedes", "made_under", "commences", "transposes", "domesticates",
         "implements", "ratifies", "cites"}  # fmt: skip
SOURCE = ("id", "jurisdiction_id", "authority_id", "title", "document_type", "canonical_url", "url_kind",
          "citation", "language", "legal_status", "status_evidence", "legal_status_detail", "status_as_of",
          "status_note", "catalogue_note", "summary", "year")  # fmt: skip
NAMES = {"ng": "Nigeria", "rw": "Rwanda"}
BATCH = 40
PAUSE = 0.25  # seconds between two requests, whoever makes them


class Site:
    def __init__(self):
        head = {"User-Agent": "open-alvary-ask-bot"}
        self._lock, self._next = threading.Lock(), 0.0
        self.client = httpx.Client(timeout=40, headers=head, limits=httpx.Limits(max_connections=6))

    def _pace(self) -> None:
        with self._lock:
            self._next = max(self._next, time.monotonic()) + PAUSE
            wait = self._next - time.monotonic()
        time.sleep(max(wait, 0))

    def get(self, path: str, name: str, params: dict | None = None) -> dict:
        kept = HOME / name
        if kept.exists():
            return json.loads(kept.read_text())
        said = "no answer"
        for _ in range(6):
            self._pace()
            try:
                r = self.client.get(SITE + path, params=params)
            except httpx.HTTPError as e:
                said = type(e).__name__
                time.sleep(2)
                continue
            if r.status_code == 200:
                part = kept.with_suffix(".part")
                part.write_text(r.text)
                part.replace(kept)
                return r.json()
            said = f"status {r.status_code}"
            if r.status_code not in (429, 502, 503):
                break
            time.sleep(min(float(r.headers.get("Retry-After") or 3), 30))
        raise SystemExit(f"{path}: {said}. Run it again to go on from here.")

    def listing(self, name: str, asked: dict) -> list[dict]:
        first = self.get("/sources", f"list-{name}-1.json", {**asked, "page": 1})
        rest = [
            self.get("/sources", f"list-{name}-{n}.json", {**asked, "page": n})
            for n in range(2, first["last_page"] + 1)
        ]
        return [x for page in (first, *rest) for x in page["items"]]


def fetch(places: list[str], again: bool) -> None:
    if again and HOME.exists():
        shutil.rmtree(HOME)
    HOME.mkdir(parents=True, exist_ok=True)
    site, lists, total = Site(), [], 0
    for place in site.get("/sources", "top.json")["facets"]["jurisdiction"]:
        j = place["value"]
        if j not in places:
            continue
        top = site.get("/sources", f"top-{j}.json", {"jurisdiction": j})
        total += top["total"]
        for kind in top["facets"]["type"]:
            asked, name = {"jurisdiction": j, "type": kind["value"]}, f"{j}-{kind['value']}"
            if kind["count"] <= LISTED:
                lists.append((name, asked))
                continue
            for year in site.get("/sources", f"top-{name}.json", asked)["facets"]["year"]:
                lists.append((f"{name}-{year['value']}", {**asked, "year": year["value"]}))
    with ThreadPoolExecutor(6) as pool:
        records = {x["id"]: x for found in pool.map(lambda a: site.listing(*a), lists) for x in found}
        todo = []
        for i in (i for i, x in records.items() if x["has_full_text"]):
            todo += [
                (f"/sources/{i}/text", f"{i}.text.json"),
                (f"/sources/{i}/legal-changes", f"{i}.chg.json"),
                (f"/rights/{i}", f"{i}.rights.json"),
                (f"/sources/{i}/relationships", f"{i}.rel.json"),
            ]
        for n, _ in enumerate(pool.map(lambda a: site.get(*a), todo), 1):
            if n % 500 == 0:
                print(f"{n} of {len(todo)} read", flush=True)
        # The record's other published texts: another version, or another language.
        more = [
            (f"/sources/{i}/text", f"{i}.text-{t['id']}.json", {"version": t["id"]})
            for i, x in records.items()
            if x["has_full_text"]
            for page in (read(f"{i}.text.json"),)
            for t in page["texts"]
            if t["id"] != (page["text"] or {}).get("id")
        ]
        print(f"{len(more)} other texts", flush=True)
        list(pool.map(lambda a: site.get(*a), more))
    (HOME / "records.json").write_text(json.dumps(list(records.values())))
    print(f"{len(records)} of {total} records, {sum(x['has_full_text'] for x in records.values())} with text")


def nested(source_id: str, version: dict, nodes: list[dict]) -> list[dict]:
    """The text's parts with their parents again, which the page reads from their spans. An indentation part
    is sent without its name, so it gets one of its own here."""
    out, open_ = [], []
    for order, n in enumerate(nodes):
        while open_ and not (
            open_[-1]["start_byte"] <= n["start_byte"] and n["end_byte"] <= open_[-1]["end_byte"]
        ):
            open_.pop()
        parent = open_[-1] if open_ else None
        node = {k: v for k, v in n.items() if k != "depth"}
        node.setdefault("id", f"nod_{version['id'].removeprefix('ver_')[:23]}_{order}")
        node.setdefault("locator", f"{parent['locator'] if parent else 'document'}__{n['kind']}_{order}")
        node |= {"source_id": source_id, "version_id": version["id"], "order": order,
                 "parent_id": parent["id"] if parent else None, "source_hash": version["content_hash"]}  # fmt: skip
        out.append(node)
        open_.append(node)
    return out


def read(name: str) -> dict:
    return json.loads((HOME / name).read_text())


def batches(records: list[dict], seeded: Corpus):
    """The records with their rights and texts, some at a time, and last the links between them."""
    places = {j.id: j.model_dump(mode="json") for j in seeded.jurisdictions}
    tongues = {t.id: t.model_dump(mode="json") for t in seeded.languages}
    offices = {a.id: a.model_dump(mode="json") for a in seeded.authorities}
    for x in records:
        j = x["jurisdiction_id"]
        places.setdefault(j, {"id": j, "name": NAMES.get(j, j), "country_code": j[:2].upper()})
        offices.setdefault(
            x["authority_id"],
            {"id": x["authority_id"], "jurisdiction_id": j, "kind": "other", "official_url": x["canonical_url"],
             "name": x["authority_id"].partition("-")[2].replace("-", " ").title()},
        )  # fmt: skip
    base = {"jurisdictions": list(places.values()), "authorities": list(offices.values())}
    sources = [{k: x[k] for k in SOURCE if x.get(k) is not None} for x in records]

    def corpus(**rows) -> Corpus:
        for r in (*rows["sources"], *rows.get("versions", ())):
            tongues.setdefault(
                r["language"], {"id": r["language"], "name": r["language"], "tag": r["language"]}
            )
        return Corpus.model_validate({**base, "languages": list(tongues.values()), **rows})

    for at in range(0, len(sources), BATCH):
        published = set()
        some, rights, versions, parts = sources[at : at + BATCH], [], [], []
        for s in some:
            if not (HOME / f"{s['id']}.text.json").exists():
                continue
            pages = [read(f"{s['id']}.text.json")]
            pages += [json.loads(f.read_text()) for f in sorted(HOME.glob(f"{s['id']}.text-*.json"))]
            pages = [p for p in pages if p["text"]]
            first = pages[0]["text"]["id"] if pages else None
            if pages:
                grant = read(f"{s['id']}.rights.json")
                rights.append(grant["record"] | {"privacy_status": "cleared", "approved_versions": []})
                if (grant.get("decision") or {}).get("full_text") is True:
                    published.add(s["id"])
            # The page opens the last reading of a file. The others in its language and of its date are earlier
            # readings, so each is named as the one the next corrects, and the page's own comes last.
            pages.sort(key=lambda p: (p["text"]["id"] == first, p["text"]["retrieved_at"], p["text"]["id"]))
            latest: dict[tuple, str] = {}
            for page in pages:
                shown = page["text"]
                file = (shown["language"], shown["effective_from"])
                prior, latest[file] = latest.get(file), shown["id"]
                versions.append({
                    "id": shown["id"], "source_id": s["id"], "canonical_url": s["canonical_url"],
                    "retrieved_at": shown["retrieved_at"], "prior_version_id": prior,
                    "raw_hash": sha256(f"{s['id']} {file}".encode()).hexdigest(),
                    "content_hash": shown["content_hash"], "canonical_text": page["canonical_text"],
                    "parser": "copy", "language": shown["language"], "effective_from": shown["effective_from"],
                    "verification_status": "verified", "content_verifier": "Published on the live site",
                    "content_verified_at": shown["retrieved_at"],
                })  # fmt: skip
                parts += nested(s["id"], shown, page["nodes"])
        batch = corpus(sources=some, rights=rights, versions=versions, structure=parts)
        # The public rights view omits internal version IDs. Name only the published
        # versions in this copy that still pass the original hash and rights checks.
        for record in batch.rights:
            if record.source_id in published:
                record.approved_versions = served_by_hash(record, batch.versions)
        yield batch

    known, links = {s["id"] for s in sources}, []
    for s in (s for s in sources if (HOME / f"{s['id']}.rel.json").exists()):
        for n, item in enumerate(read(f"{s['id']}.rel.json")["items"]):
            if item["kind"] in LINKS and item["source_id"] in known and item.get("evidence_url"):
                links.append({
                    "id": f"copy-{len(links)}-{n}", "source_id": s["id"], "target_source_id": item["source_id"],
                    "kind": item["kind"], "effective_date": item.get("effective_date"),
                    "evidence_url": item["evidence_url"], "verified": bool(item.get("verified")),
                })  # fmt: skip
    yield corpus(sources=sources, amendments=links)


def changes(records: list[dict]) -> list[dict]:
    rows = []
    for x in records:
        if (HOME / f"{x['id']}.chg.json").exists():
            for c in read(f"{x['id']}.chg.json")["items"]:
                away = c.get("relation") == "on_words_put_in"
                if away and c.get("amended_work_id"):
                    continue  # the amended law's own copy has it
                rows.append({
                    "event_id": c["event_id"], "affected_work": None if away else x["id"],
                    "affected_citation": c.get("amended_law") if away else None,
                    "affected_provision": c["affected"] if away and c["affected"] != "whole" else None,
                    "put_in_by_work": x["id"] if away else c.get("put_in_by_work_id"),
                    "put_in_by_locator": c.get("put_in_by_locator"),
                    "put_in_by_provision": c.get("put_in_by_provision"), "effect": c["effect"],
                    "scope": "whole" if c["affected"] == "whole" else "explicit_nodes",
                    "locators": [] if away else c.get("affected_locators") or [], "inserted": c.get("inserted") or [],
                    "insert_after": c.get("insert_after"), "amending_work": c.get("amending_work_id"),
                    "amending_citation": c.get("amending_citation"), "amending_provision": c.get("amending_provision"),
                    "date_from": c.get("effective_from"), "date_to": c.get("effective_until"), "precision": c["precision"],
                    "conditions": c.get("conditions"), "evidence_url": c.get("evidence_url"), "note": c.get("note"),
                    "in_texts": json.dumps({t["content_hash"]: t["in_this_text"] for t in c["texts"]}),
                    "supersedes_event_id": c.get("supersedes"), "amending_words": c.get("amending_words"),
                })  # fmt: skip
    return rows


def load(places: list[str]) -> None:
    engine = engine_for()
    # The catalogue is overwritten record by record: never one that anybody else reads.
    if engine.dialect.name != "postgresql" or make_url(engine.url).host != "127.0.0.1":
        raise SystemExit("load writes to a PostgreSQL on this computer (127.0.0.1) only")
    store, started = Store(engine), time.monotonic()
    records = [x for x in read("records.json") if x["jurisdiction_id"] in places]
    for n, corpus in enumerate(batches(records, store.load())):
        store.save(corpus)
        print(f"{min((n + 1) * BATCH, len(records))} of {len(records)} saved", flush=True)
    rows = changes(records)
    if rows:
        columns = ", ".join(rows[0])
        values = ", ".join("CAST(:in_texts AS jsonb)" if c == "in_texts" else f":{c}" for c in rows[0])
        with engine.begin() as connection:
            table = namespace(connection).qualified(connection, "corpus", "legal_change")
            connection.execute(
                text(
                    f"INSERT INTO {table} ({columns}, reviewed_by, reviewed_at) VALUES ({values},"
                    " 'Published on the live site', now()) ON CONFLICT (event_id) DO NOTHING"
                ),
                rows,
            )
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text("ANALYZE"))
    print(f"Loaded in {time.monotonic() - started:.0f} s; {len(rows)} reviewed changes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("step", choices=("fetch", "load"))
    parser.add_argument("--again", action="store_true", help="fetch everything afresh")
    parser.add_argument("--places", nargs="+", default=["ng"], help="the jurisdictions to copy")
    a = parser.parse_args()
    sys.exit(fetch(a.places, a.again) if a.step == "fetch" else load(a.places))
