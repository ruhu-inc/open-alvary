"""Fetch a country's approved work list of catalogued documents in the cloud: the Cloud Run job
corpus-fetcher (deployment/gcp/ingestion_jobs.sh fetch).

The work list is in the corpus bucket (work/<country>/fetch.json, written with the operator's
approval by `python -m ingestion.nigeria fetch-worklist`). It is shared out by host: each host's
items go to one task only (CLOUD_RUN_TASK_INDEX of CLOUD_RUN_TASK_COUNT), so the wait between
requests to a host holds across the job, and the busiest hosts are spread first. Each task:

- fetches its items politely (ingestion.polite: who we are, robots.txt, at least the work list's
  delay between requests to a host, its stated rate limit, redirects only onto the source's hosts),
  with a stored item's validators (If-None-Match, If-Modified-Since), so an unchanged file is not
  taken again;
- sniffs each answer's type (a PDF or Word document, a web page, the court's JSON record) and
  enforces its size limit; it parses nothing else (reading the files is a later step), except a
  National Industrial Court record page the work list asks it to catalogue (catalogue_from_page):
  that page, fetched whole and once, is stored as any web page and also read by the catalogue's own
  rule (nigeria.nicn_entry), its entry (kind, listing, header as printed) kept in the sidecar and the
  item's fetch record for `pull-fetched` to record in the ledger; an empty record is recorded as
  empty, and no file is stored for it;
- stores a file once, by its fingerprint: sources/<country>/<source>/<sha256>.<ext> with a sidecar
  <sha256>.json (the address, the final address after redirects, when, the status, content type,
  length, ETag and Last-Modified, the fingerprint, the listing's details and the item's id). A file
  already stored from another listing (another source, or a later run) is not stored again: the
  listing is added to it as another occurrence (<sha256>.occurrences/<item key>.json, and the
  sidecar's other_sources);
- records each item done (work/<country>/fetched/<key>.json, and a marker under fetch-done/<work
  list id>/, so a stopped run is run again and skips what it did), each failure (fetch-failed/), and
  each host it stops on: a refusal, a bot check or repeated failures stop that host, and the task
  goes on to its next host (fetch-stopped/<work list id>/).

Nothing here holds a key: the job runs as its own service account.
"""

import hashlib
import json
import os
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from urllib.parse import urljoin, urlsplit

from ingestion import corpus_store, polite, registry, rwanda

OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # an old Word document (and other Office files)


class NotTaken(Exception):
    """An answer that is not what the item should be (an HTML page for a PDF, a damaged file)."""


def stamp() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def share_by_host(items: list[dict], task: int, tasks: int) -> list[dict]:
    """This task's items: every item of the hosts given to it. Hosts are dealt out busiest first,
    each to the task with the fewest items so far, so no host is ever fetched by two tasks."""
    counts: dict[str, int] = {}
    for item in items:
        counts[item["host"]] = counts.get(item["host"], 0) + 1
    load, owner = [0] * tasks, {}
    for host in sorted(counts, key=lambda h: (-counts[h], h)):
        chosen = min(range(tasks), key=lambda t: (load[t], t))
        owner[host] = chosen
        load[chosen] += counts[host]
    return [item for item in items if owner[item["host"]] == task]


def sniff(data: bytes, expect: str) -> tuple[str, str]:
    """What a fetched answer is, by its bytes, judged against what the item should be: a document
    (PDF or Word, by rwanda.file_kind; an old .doc), a web page, or the court's JSON record."""
    kind = rwanda.file_kind(data)
    start = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    page = start.startswith((b"<!doctype html", b"<html")) or b"<html" in start or b"<body" in start
    if expect == "json":
        try:
            if isinstance(json.loads(data), dict):
                return ".api.json", "application/json"
        except ValueError:
            pass
        raise NotTaken("not the court's JSON record")
    if expect == "html":
        if page:
            return ".html", "text/html"
        if kind:
            return kind
        raise NotTaken("not a web page")
    if kind:
        return kind
    if data.startswith(OLE):
        return ".doc", "application/msword"
    if page:
        raise NotTaken("a web page instead of the document (an error, a notice or a viewer page)")
    raise NotTaken("not a PDF or a Word document")


def unwrapped(data: bytes) -> bytes:
    """The document a JSON answer carries base64-encoded (a site that serves its files only that way, such
    as Uganda's Personal Data Protection Office): the first string anywhere in the JSON that decodes to a
    PDF or Word file, a "data:...;base64," prefix allowed. The shape of the JSON is not assumed."""
    import base64
    import binascii

    try:
        value = json.loads(data)
    except ValueError:
        raise NotTaken("not the JSON answer that wraps the file") from None
    stack = [value]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, str) and len(node) >= 64:
            text = node.split("base64,", 1)[1] if node.startswith("data:") and "base64," in node else node
            try:
                raw = base64.b64decode(text, validate=True)
            except (binascii.Error, ValueError):
                continue
            if rwanda.file_kind(raw) or raw.startswith(OLE):
                return raw
    raise NotTaken("the JSON answer carries no base64-encoded PDF or Word file")


class Fetcher:
    """One task's share of a work list, fetched host by host."""

    def __init__(self, store, worklist: dict, client=None, log: Callable[[str], None] = print, task: int = 0):
        self.store, self.worklist, self.log, self.task = store, worklist, log, task
        self.country = worklist["country"]
        self.prefix = f"work/{self.country}/"
        self.wid = worklist["id"]
        hosts, windows = set(), {}
        for meta in worklist["sources"].values():
            hosts |= set(meta["file_hosts"])
            windows |= {h: tuple(w) for h, w in (meta.get("windows") or {}).items()}
        self.client = client or polite.PoliteClient(hosts, delay=worklist["delay"], windows=windows, log=log)
        self.done = {n.rsplit("/", 1)[-1] for n in store.list(f"{self.prefix}fetch-done/{self.wid}/")}
        self.held: dict[str, str] = {}  # sha256 -> the stored file's name
        for name in store.list(f"sources/{self.country}/"):
            leaf = name.rsplit("/", 1)[-1]
            sidecar = leaf.endswith(".json") and not leaf.endswith(".api.json")
            if ".occurrences/" not in name and not sidecar:
                self.held.setdefault(leaf.split(".", 1)[0], name)

    def run(self, items: list[dict]) -> dict:
        totals = {
            "items": len(items),
            "skipped": 0,
            "stored": 0,
            "already_stored": 0,
            "unchanged": 0,
            "empty": 0,
            "failed": 0,
        }
        stopped = []
        by_host: dict[str, list[dict]] = {}
        for item in items:
            by_host.setdefault(item["host"], []).append(item)
        for host, queue in by_host.items():
            self.log(f"task {self.task + 1}: {host}: {len(queue)} items")
            failures = misses = gone = 0
            for n, item in enumerate(queue):
                if item["key"] in self.done:
                    totals["skipped"] += 1
                    continue
                try:
                    outcome = self.fetch(item)
                    totals[outcome] += 1
                    failures = misses = gone = 0
                except polite.Refused as error:  # a refusal or a bot check: this host is left alone
                    self.failed(item, f"refused: {error}")
                    totals["failed"] += 1
                    stopped.append(self.stop(host, f"refused or bot check: {error}", queue[n:]))
                    break
                except polite.Unreachable as error:
                    self.failed(item, f"no answer: {error}")
                    totals["failed"] += 1
                    failures += 1
                    if failures >= 3:
                        stopped.append(
                            self.stop(host, f"no answer {failures} times in a row: {error}", queue[n:])
                        )
                        break
                except Gone as error:  # the Central Bank, 2026-12-08: a third of its 2004-2006 files are gone
                    self.failed(item, str(error))
                    totals["failed"] += 1
                    gone += 1
                    if gone >= GONE_IN_A_ROW:  # a whole archive moved, not a few files missing
                        stopped.append(
                            self.stop(host, f"{gone} files gone in a row; the last: {error}", queue[n:])
                        )
                        break
                except Exception as error:  # noqa: BLE001 - this item's failure, recorded; the task goes on
                    known = (polite.Disallowed, polite.OffHost, polite.TooLarge, NotTaken, HttpFailure)
                    self.failed(
                        item, str(error) if isinstance(error, known) else f"{type(error).__name__}: {error}"
                    )
                    totals["failed"] += 1
                    misses += 1
                    if misses >= 10:
                        stopped.append(self.stop(host, f"10 failures in a row; the last: {error}", queue[n:]))
                        break
                if (n + 1) % 50 == 0:
                    self.log(f"task {self.task + 1}: {host}: {n + 1} of {len(queue)} ({json.dumps(totals)})")
        return totals | {"hosts_stopped": stopped}

    def renewed(self, item: dict, renew: dict, hosts) -> str:
        """A file served only through a signed link whose token expires (Ghana's NIC): a fresh link
        from the feed the catalogue read, checked to name the same file as the work list's address."""
        answer = self.client.get(renew["feed"], hosts=hosts)
        if answer.status != 200:
            raise HttpFailure(f"HTTP {answer.status} renewing the signed link")
        value = json.loads(answer.content)
        for step in renew["at"]:
            try:
                value = value[step]
            except (KeyError, IndexError, TypeError):
                raise NotTaken(f"the feed gave no signed link at {renew['at']}") from None
        fresh = urljoin(renew["base"], str(value))
        if without_query(fresh) != item["url"]:
            raise NotTaken("the renewed signed link names another file than the work list's")
        return fresh

    def fetch(self, item: dict) -> str:
        known = item.get("known") or {}
        headers = {}
        if known.get("etag"):
            headers["If-None-Match"] = known["etag"]
        if known.get("last_modified"):
            headers["If-Modified-Since"] = known["last_modified"]
        hosts = self.worklist["sources"][item["source"]]["file_hosts"]
        renew = (item.get("listed") or {}).get("renew")
        url = self.renewed(item, renew, hosts) if renew else item["url"]
        answer = self.client.get(url, limit=item["size_limit"], hosts=hosts, headers=headers or None)
        if renew:  # the signed link's token is never kept: not in the final address, not in redirects
            answer.final_url = without_query(answer.final_url)
            answer.redirects = [without_query(r) if isinstance(r, str) else r for r in answer.redirects or []]
        validators = {
            "etag": answer.headers.get("etag"),
            "last_modified": answer.headers.get("last-modified"),
            "content_length": answer.headers.get("content-length"),
        }
        validators = {k: v for k, v in validators.items() if v}
        base = {
            "item": item["item"],
            "key": item["key"],
            "source": item["source"],
            "url": item["url"],
            "final_url": answer.final_url,
            "redirects": answer.redirects,
            "retrieved_at": stamp(),
            "status": answer.status,
            "content_type": answer.headers.get("content-type"),
            "validators": validators,
            "worklist": self.wid,
        }
        if answer.status == 304 and known.get("sha256"):
            kept = {k: v for k, v in known.items() if k in ("etag", "last_modified")}
            return self.record(
                base
                | {
                    "outcome": "unchanged",
                    "how": "304 Not Modified",
                    "sha256": known["sha256"],
                    "bytes": None,
                    "stored": known["stored"],
                    "suffix": "." + known["stored"].rsplit("/", 1)[-1].split(".", 1)[1],
                    "validators": kept | validators,
                }
            )
        if answer.status in (404, 410):
            raise Gone(f"HTTP {answer.status}")
        if answer.status != 200:
            raise HttpFailure(f"HTTP {answer.status}")
        content = answer.content
        if (item.get("listed") or {}).get("wrapped") == "base64-json":
            content = unwrapped(answer.content)
            base |= {"unwrapped": "base64 inside a JSON answer", "wrapped_bytes": len(answer.content)}
        suffix, media_type = sniff(content, item["expect"])
        sha = hashlib.sha256(content).hexdigest()
        base |= {"sha256": sha, "bytes": len(content), "suffix": suffix}
        catalogue = (
            self.catalogue(item, answer) if (item.get("listed") or {}).get("catalogue_from_page") else None
        )
        if catalogue is not None:
            base |= {"record_id": item["listed"].get("record_id"), "catalogue": catalogue}
            if catalogue.get("empty"):  # no parties, no suit number: rejected, as read_nicn rejects it
                return self.record(base | {"outcome": "empty", "stored": None})
        if known.get("sha256") == sha:
            return self.record(
                base | {"outcome": "unchanged", "how": "same fingerprint", "stored": known["stored"]}
            )
        sidecar = {
            **{
                k: base[k]
                for k in ("item", "source", "url", "final_url", "redirects", "retrieved_at", "status")
            },
            "content_type": base["content_type"],
            "content_length": validators.get("content_length"),
            "etag": validators.get("etag"),
            "last_modified": validators.get("last_modified"),
            "bytes": len(content),
            "sha256": sha,
            "type": (catalogue or {}).get("type") or item.get("type"),
            "listed": (catalogue or {}).get("listed") or item.get("listed"),
            **(
                {"listed_raw": catalogue["listed_raw"], "listed_in_work_list": item.get("listed")}
                if catalogue
                else {}
            ),
            "record_url": item.get("record_url"),
            "listing_url": item.get("listing_url"),
            "alternate_urls": item.get("alternate_urls"),
            "approval": self.worklist.get("approval"),
            "worklist": self.wid,
            "fetched_by": {
                "job": "corpus-fetcher",
                "execution": os.environ.get("CLOUD_RUN_EXECUTION"),
                "task": self.task,
            },
            "other_sources": [],
        }
        held = self.held.get(sha)
        if held:  # the same bytes already stored from another listing: one file, another occurrence
            return self.occurrence(held, sidecar, base)
        name = corpus_store.source_name(self.country, item["source"], sha, suffix)
        self.store.put(name, content, media_type, {"sha256": sha, "url": item["url"]})
        self.store.put(
            name[: -len(suffix)] + ".json",
            (json.dumps(sidecar, ensure_ascii=False, indent=1) + "\n").encode(),
            "application/json",
        )
        self.held[sha] = name
        self.log(f"stored {item['item'][:90]} ({len(content) // 1024} KB)")
        return self.record(base | {"outcome": "stored", "stored": self.store.uri(name)})

    def catalogue(self, item: dict, answer) -> dict:
        """A National Industrial Court record's catalogue entry, built from the page just fetched (the
        whole page, read once) by the catalogue's own rule (nigeria.nicn_entry): its kind, what it
        lists and its header as printed; or, for an empty record, that it is empty."""
        from ingestion import nigeria

        record_id = item["listed"]["record_id"]
        entry = nigeria.nicn_entry(
            record_id, answer.text, item.get("front_listing"), len(answer.content), False
        )
        if entry is None:
            return {"empty": True, "reason": "an empty record"}
        kind, listed, raw = entry
        return {"type": kind, "listed": listed, "listed_raw": raw}

    def occurrence(self, held: str, sidecar: dict, base: dict) -> str:
        stem = held.rsplit(".", 2)[0] if held.endswith(".api.json") else held.rsplit(".", 1)[0]
        occurrence = {k: v for k, v in sidecar.items() if k != "other_sources"}
        self.store.put(
            f"{stem}.occurrences/{base['key']}.json",
            (json.dumps(occurrence, ensure_ascii=False, indent=1) + "\n").encode(),
            "application/json",
            replace=True,
        )
        same_as = None
        try:  # the file's own sidecar lists its other occurrences too (the occurrence objects decide)
            first = json.loads(self.store.get(f"{stem}.json"))
            same_as = first.get("item")
            others = first.setdefault("other_sources", [])
            if all(o.get("item") != base["item"] for o in others):
                others.append({k: sidecar[k] for k in ("item", "source", "url", "retrieved_at")})
                self.store.put(
                    f"{stem}.json",
                    (json.dumps(first, ensure_ascii=False, indent=1) + "\n").encode(),
                    "application/json",
                    replace=True,
                )
        except Exception as error:  # noqa: BLE001 - the occurrence object above is the record
            self.log(f"sidecar of {held} not updated: {type(error).__name__}: {error}")
        self.log(f"already stored as {held}: {base['item'][:80]}")
        return self.record(
            base | {"outcome": "already_stored", "stored": self.store.uri(held), "same_file_as": same_as}
        )

    def record(self, fetched: dict) -> str:
        body = (json.dumps(fetched, ensure_ascii=False, indent=1) + "\n").encode()
        self.store.put(f"{self.prefix}fetched/{fetched['key']}.json", body, "application/json", replace=True)
        self.store.put(
            f"{self.prefix}fetch-done/{self.wid}/{fetched['key']}", b"", "text/plain", replace=True
        )
        self.done.add(fetched["key"])
        return fetched["outcome"]

    def failed(self, item: dict, reason: str) -> None:
        self.log(f"failed {item['item'][:90]}: {reason[:200]}")
        failure = {
            "item": item["item"],
            "url": item["url"],
            "at": stamp(),
            "reason": reason[:500],
            "worklist": self.wid,
        }
        self.store.put(
            f"{self.prefix}fetch-failed/{item['key']}.json",
            json.dumps(failure, ensure_ascii=False).encode(),
            "application/json",
            replace=True,
        )

    def stop(self, host: str, reason: str, left: list[dict]) -> dict:
        stop = {
            "host": host,
            "at": stamp(),
            "reason": reason[:500],
            "sources": sorted({i["source"] for i in left}),
            "items_left": len(left),
            "task": self.task,
            "worklist": self.wid,
        }
        self.log(f"stopped {host}: {reason[:200]} ({len(left)} items left)")
        self.store.put(
            f"{self.prefix}fetch-stopped/{self.wid}/{host}.json",
            json.dumps(stop, ensure_ascii=False).encode(),
            "application/json",
            replace=True,
        )
        return stop


def without_query(url: str) -> str:
    return urlsplit(url)._replace(query="", fragment="").geturl()


GONE_IN_A_ROW = 100


class HttpFailure(Exception):
    """The site answered, but not with the file (a 404, a 500 after a second try)."""


class Gone(HttpFailure):
    """The site answered that the file is not there (404 or 410): a healthy answer about one file, not a
    sign the site is in trouble, so it does not count toward the run of failures that stops a host."""


def main() -> int:
    # Named and enabled (ingestion.registry), never assumed: each execution names its country.
    country = registry.require(os.environ.get("FETCH_COUNTRY"), "fetch")
    task = int(os.environ.get("CLOUD_RUN_TASK_INDEX", "0"))
    tasks = int(os.environ.get("CLOUD_RUN_TASK_COUNT", "1"))
    store = corpus_store.open_store()
    worklist = json.loads(store.get(f"work/{country}/fetch.json"))
    if worklist.get("country") != country:
        # Its files would be stored under sources/<its country>/: a work list is fetched only for its own.
        raise SystemExit(
            f"the work list in work/{country}/ is {worklist.get('country')!r}'s, not {country!r}'s"
        )
    approval = worklist.get("approval") or {}
    if not (approval.get("approved_by") and approval.get("basis")):
        raise SystemExit("the work list has no recorded approval")
    if float(worklist.get("delay") or 0) < polite.LEAST_DELAY:
        raise SystemExit(f"the work list's delay is under {polite.LEAST_DELAY} seconds")
    mine = share_by_host(worklist["items"], task, tasks)
    hosts = sorted({i["host"] for i in mine})
    print(
        f"task {task + 1} of {tasks}: {len(mine)} of {worklist['items_total']} items, hosts {hosts}",
        flush=True,
    )
    fetcher = Fetcher(store, worklist, log=lambda m: print(m, flush=True), task=task)
    try:
        result = fetcher.run(mine)
    finally:
        fetcher.client.close()
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
