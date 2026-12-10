"""The catalogue engine a country's sources run on (docs/architecture/multi-country-ingestion-design.md, 5.5):
the catalogue of one source's listing into the country's sync ledger, the kept answers read again
(`reparse`), likely duplicates, the fetch work list for the corpus-fetcher job, what that job did
(`pull-fetched`), the mirror to the bucket and a status line per source.

It is Nigeria's (ingestion/nigeria.py), with the country as a parameter: a country module gives a
`Country` (its code, staging folder, sources, readers and document types) and gets the same commands:

    python -m ingestion.countries.gh catalogue parliament-repository   # listings only, politely
    python -m ingestion.countries.gh catalogue all                     # every source due, held ones left out
    python -m ingestion.countries.gh reparse parliament-repository     # kept answers read again, no network
    python -m ingestion.countries.gh status
    python -m ingestion.countries.gh fetch-worklist --approved-by NAME --basis "where and when approved"
    python -m ingestion.countries.gh pull-fetched
    python -m ingestion.countries.gh push-held

Nigeria keeps its own copy of this logic until it moves onto the engine behind a replay check (`reparse`
from its kept answers giving the same ledger items). The listing helpers that do not depend on a country
(clean, to_date, sane_title, on_path, Failures, SourceStopped …) are Nigeria's, imported from there.
"""

import argparse
import fcntl
import hashlib
import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from ingestion import polite, registry
from ingestion.nigeria import (  # noqa: F401 - re-exported for the country readers
    Failures,
    SourceStopped,
    _json,
    _ok,
    _soup,
    _title_key,
    clean,
    file_name,
    fragment,
    https,
    on_path,
    sane_title,
    to_date,
    year_in,
)
from ingestion.sync import Ledger, now, stamp

LARGEST = 128 * 1024**2  # the largest file a work list lets the fetch job take


@dataclass
class Country:
    """What the engine needs of a country: its code, its private staging folder, its approved sources
    (each with name, publisher, url, kinds, robots, terms, wave, hosts, file_hosts, cadence, fetch and,
    when it waits for the owner, held), a reader per source, the document types its items may have, and
    which sources' items are web pages rather than files."""

    code: str
    staging: Path
    sources: dict[str, dict]
    readers: dict[str, Callable]
    types: tuple[str, ...]
    html_sources: frozenset[str] = field(default_factory=frozenset)
    # The bucket folder for its state (state/<folder>/) and work lists (work/<folder>/): the code, unless
    # another module already keeps that country's ledger there (Rwanda's regulators beside ingestion.rwanda,
    # whose ledger is state/rw/sync-ledger.json). Its files still go under sources/<code>/<source>/.
    state: str | None = None
    # The owner's list reviews (ingestion/catalogue/<code>-left-out-<date>.csv: url, source, title,
    # left_out_as, reason): an item whose address is in one is never put in a fetch work list, however
    # often its listing is catalogued again. Removing its row is how the owner takes it back.
    left_out: tuple[Path, ...] = ()

    @property
    def folder(self) -> str:
        return self.state or self.code

    @property
    def worklist(self) -> str:
        return f"work/{self.folder}/fetch.json"

    def ledger(self) -> Ledger:
        return Ledger(self.staging / "sync-ledger.json")


class Found:
    """What a reader found in one source's listing (as nigeria.Found): the items to fetch, one per
    document with its provenance; the entries listed without a file; what it rejected and why."""

    def __init__(self, source_id: str, types: tuple[str, ...]):
        self.source = source_id
        self.types = types
        self.items: dict[str, dict] = {}
        self.without_file: list[dict] = []
        self.rejected: list[dict] = []
        self.notes: list[str] = []
        self.cursor: dict | None = None
        self.complete = True
        self.resumable = False

    def add(
        self,
        url: str,
        type_: str,
        listed: dict,
        *,
        raw=None,
        listing_url: str | None = None,
        record_url: str | None = None,
        alternates: list[str] | None = None,
        refused: str | None = None,
    ) -> dict:
        if type_ not in self.types:
            raise ValueError(f"unknown type {type_}")
        listed = {k: v for k, v in listed.items() if v not in (None, "", [], {})}
        held = self.items.get(url)
        if held is not None:  # the same file listed again: its other listing kept beside the first
            other = {"listed": listed, "listing_url": listing_url, "record_url": record_url}
            other = {k: v for k, v in other.items() if v}
            if listed != held["listed"] and other not in held.setdefault("also_listed_as", []):
                held["also_listed_as"].append(other)
            for alternate in alternates or []:
                if alternate != url and alternate not in held.setdefault("alternate_urls", []):
                    held["alternate_urls"].append(alternate)
            if not held.get("also_listed_as"):
                held.pop("also_listed_as", None)
            return held
        item = {"url": url, "type": type_, "listed": listed, "source": self.source}
        if listing_url:
            item["listing_url"] = listing_url
        if record_url:
            item["record_url"] = record_url
        if raw is not None:
            item["listed_raw"] = raw
        alternates = [a for a in dict.fromkeys(alternates or []) if a and a != url]
        if alternates:
            item["alternate_urls"] = alternates
        if refused:
            item["refused"] = refused
        self.items[url] = item
        return item

    def no_file(self, type_: str, listed: dict, reason: str, **provenance) -> None:
        entry = {"type": type_, "reason": reason, **{k: v for k, v in listed.items() if v not in (None, "")}}
        self.without_file.append(entry | {k: v for k, v in provenance.items() if v})

    def reject(self, reason: str, **what) -> None:
        self.rejected.append({"reason": reason, **{k: v for k, v in what.items() if v not in (None, "")}})


# --- a catalogue run -------------------------------------------------------------------------------


def runs_of(country: Country, source_id: str) -> list[Path]:
    folder = country.staging / "catalogue" / source_id
    return sorted(p for p in folder.iterdir() if (p / "index.json").exists()) if folder.exists() else []


def _count(values) -> dict:
    out: dict = {}
    for value in values:
        out[value] = out.get(value, 0) + 1
    return dict(sorted(out.items()))


def stated_bytes(listed: dict) -> int | None:
    size = listed.get("size_bytes") or (listed.get("file") or {}).get("size_bytes")
    return int(size) if isinstance(size, int | float) or (isinstance(size, str) and size.isdigit()) else None


def catalogue(
    country: Country,
    source_id: str,
    delay: float = polite.LEAST_DELAY,
    budget: int | None = None,
    log=print,
    client=None,
    replay: polite.ReplayClient | None = None,
) -> dict:
    """Read one source's listing politely and record what it lists in the country's ledger. Every
    answer is kept in catalogue/<source>/<run>/; with `replay` the listing is read again from a run's
    kept answers, without the site. A listing that stops early is recorded as stopped, never as
    "nothing listed", and items it did not reach are not marked gone."""
    registry.require(country.code, "catalogue")
    source = country.sources[source_id]
    if source.get("held") and replay is None:
        raise SourceStopped(f"{source_id} is held: {source['held']}")
    started = now()
    label = "reparse" if replay else "catalogue"
    run_id = f"{started.strftime('%Y-%m-%dT%H%M%S')}-{label}-{source_id}"
    if (country.staging / "catalogue" / source_id / run_id).exists():
        run_id += f"-{len(list((country.staging / 'catalogue' / source_id).glob(run_id + '*'))) + 1}"
    ledger = country.ledger()
    state = dict(replay.index.get("state_before") or {}) if replay is not None else {}
    if replay is not None:
        budget = replay.index.get("budget")
        client = replay
    state["run_date"] = started.date().isoformat()
    recorder = None
    own = client is None
    if replay is None and (own or getattr(client, "record", False) is None):
        recorder = polite.Recorder(country.staging / "catalogue" / source_id / run_id)
    if own:
        client = polite.PoliteClient(
            set(source["hosts"]) | set(source["file_hosts"]),
            delay=max(delay, float(source.get("delay") or 0)),
            timeout=float(source.get("timeout") or 60.0),
            windows=source.get("windows"),
            log=log,
            record=recorder,
            extra_intermediates=polite.intermediates(source.get("intermediates")),
        )
    elif recorder is not None:
        client.record = recorder
    found = Found(source_id, country.types)
    outcome = "ok"
    try:
        country.readers[source_id](client, found, state, log=log, budget=budget)
    except polite.Refused as error:
        outcome = f"stopped: refused or bot check: {error}"
    except polite.Disallowed as error:
        outcome = f"stopped: robots.txt: {error}"
    except polite.Unreachable as error:
        outcome = f"stopped: no answer: {error}"
    except polite.OffHost as error:
        outcome = f"stopped: off the source's hosts: {error}"
    except SourceStopped as error:
        outcome = f"stopped: {error}"
    except Exception as error:  # noqa: BLE001 - recorded, and the check is marked incomplete
        outcome = f"error: {type(error).__name__}: {error}"
    finally:
        if own:
            client.close()
    if outcome != "ok":
        log(f"{source_id}: {outcome}")
    requests = sum(client.requests.values())
    if recorder is not None:
        recorder.close(
            {
                "run": run_id,
                "source": source_id,
                "started_at": stamp(started),
                "state_before": state,
                "budget": budget,
                "outcome": outcome,
                "robots": client.robots_state(),
            }
        )
    crawl = {
        "complete": found.complete and outcome == "ok",
        "outcome": outcome if not replay else f"{outcome} (read again from run {replay.index.get('run')})",
        "pages_read": requests,
        "files": list(found.items.values()),
    }
    cursor = found.cursor or {"items": len(found.items)}
    checked = dict(ledger.source(source_id))
    changes = ledger.observe_listing(
        source_id,
        source["url"],
        source["cadence"],
        crawl,
        run_id,
        cursor=cursor,
        at=started,
        shown=lambda i: i["listed"],
    )
    if replay is not None:  # reading kept answers again is not a check of the site
        state_now = ledger.data["sources"][source_id]
        for key in ("last_checked_at", "last_check_outcome", "last_check_complete", "next_due", "cursor"):
            if key in checked:
                state_now[key] = checked[key]
        state_now["last_reparsed_at"] = stamp(started)
    for item in found.items.values():
        record = ledger.data["items"][f"{source_id}:{item['url']}"]
        for key in ("refused", "also_listed_as"):
            if item.get(key):
                record[key] = item[key]
            else:
                record.pop(key, None)
    state_out = ledger.data["sources"][source_id]
    state_out["counts"]["items_held_in_ledger"] = sum(
        1 for r in ledger.data["items"].values() if r.get("source") == source_id and not r.get("gone")
    )
    if replay is None:
        state_out["last_run"] = run_id
    ledger.save_source(source_id)
    path = country.staging / "catalogue" / f"{source_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "source": source_id,
                **{k: v for k, v in source.items() if k != "seeds"},
                "checked_at": stamp(started),
                "run": run_id,
                "outcome": crawl["outcome"],
                "complete": crawl["complete"],
                "requests": dict(client.requests),
                "robots": {host: robots.get("note") for host, robots in client.robots_state().items()},
                "refused_by_robots": getattr(client, "refused_paths", []),
                "notes": found.notes,
                "items": list(found.items.values()),
                "without_file": found.without_file,
                "rejected": found.rejected,
            },
            ensure_ascii=False,
            indent=1,
        )
        + "\n"
    )
    summary = {
        "run": run_id,
        "source": source_id,
        "started_at": stamp(started),
        "finished_at": stamp(now()),
        "outcome": crawl["outcome"],
        "complete": crawl["complete"],
        "requests": requests,
        "items": len(found.items),
        "items_in_ledger": state_out["counts"]["items_held_in_ledger"],
        "refused": sum(1 for i in found.items.values() if i.get("refused")),
        "without_file": len(found.without_file),
        "rejected": len(found.rejected),
        "types": _count(i["type"] for i in found.items.values()),
        "stated_bytes": sum(stated_bytes(i["listed"]) or 0 for i in found.items.values()),
        "changes": {k: len(v) for k, v in changes.items()},
        "cursor": cursor,
    }
    runs = country.staging / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    (runs / f"{run_id}.json").write_text(json.dumps({**summary, "changed_items": changes}, indent=1) + "\n")
    return summary


def reparse(country: Country, source_id: str, log=print) -> dict:
    """The latest whole run of a source read again from its kept answers, without the site."""
    runs = runs_of(country, source_id)
    if not runs:
        raise ValueError(f"{source_id} has no kept listing runs")
    index = {run: json.loads((run / "index.json").read_text()) for run in runs}
    whole = [run for run in runs if index[run].get("outcome") == "ok"]
    run = (whole or runs)[-1]
    return catalogue(country, source_id, log=log, replay=polite.ReplayClient(run, log=log))


# --- likely duplicates ------------------------------------------------------------------------------


def duplicate_keys(record: dict) -> list[tuple[str, str]]:
    """What may make two items the same document: (type, normalised title with its year), or an
    instrument's (type, number, year)."""
    listed, kind = record.get("listed") or {}, record.get("type") or ""
    keys = []
    title = _title_key(listed.get("title") or "")
    words = title.split()
    if (
        len(words) >= 2
        and any(not w.isdigit() for w in words)
        and any(w.isdigit() and len(w) == 4 for w in words)
    ):
        keys.append(("title", f"{kind} {title}"))
    year = listed.get("year")
    for name in ("number", "act_number", "instrument_number", "notice_number"):
        if listed.get(name) and year:
            number = "".join(ch for ch in str(listed[name]).upper() if ch.isalnum())
            keys.append(("number", f"{kind} {name} {number} {year}"))
    return keys


def flag_duplicates(country: Country) -> dict:
    """Each item that may be the same document as another (any source) marked `likely_duplicates`."""
    path = country.staging / "sync-ledger.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            ledger = Ledger(path)
            groups: dict[tuple, list[str]] = {}
            for item_id, record in sorted(ledger.data["items"].items()):
                if not record.get("gone"):
                    for key in duplicate_keys(record):
                        groups.setdefault(key, []).append(item_id)
            flags: dict[str, list[dict]] = {}
            for (by, _), members in groups.items():
                if len(members) < 2 or len(members) > 20:
                    continue
                for item_id in members:
                    for other in members:
                        if other != item_id and all(f["item"] != other for f in flags.get(item_id, [])):
                            flags.setdefault(item_id, []).append({"item": other, "by": by})
            for item_id, record in ledger.data["items"].items():
                if item_id in flags:
                    record["likely_duplicates"] = sorted(flags[item_id], key=lambda f: f["item"])
                else:
                    record.pop("likely_duplicates", None)
            tmp = path.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(ledger.data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
            tmp.replace(path)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
    return {"items_flagged": len(flags)}


# --- the fetch work list and what the fetch did -----------------------------------------------------


def item_key(item_id: str) -> str:
    return hashlib.sha256(item_id.encode()).hexdigest()


def host_of(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def size_limit(stated: int | None) -> int:
    from ingestion.pipeline import MAX_BYTES

    if not stated:
        return LARGEST
    return max(MAX_BYTES, min(LARGEST, int(stated * 1.25)))


def left_out_by_review(country: Country) -> dict[str, str]:
    """The addresses the owner's list reviews left out, with how and why (`left_out_as: reason`)."""
    import csv

    left: dict[str, str] = {}
    for path in country.left_out:
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                left[row["url"]] = f"{row['left_out_as']}: {row['reason']}"
    return left


def _changed_since_fetch(record: dict) -> bool:
    fetched = record.get("last_fetched") or ""
    return any(
        h.get("change") == "listing changed" and h.get("at", "") > fetched for h in record.get("history", [])
    )


def fetch_worklist(
    country: Country, approval: dict, sources: list[str] | None = None, recheck: bool = False
) -> dict:
    """The items the corpus-fetcher job fetches (nigeria.fetch_worklist's format, so the job reads it as
    it reads Nigeria's): every item not yet stored, every stored item whose listing changed since (or
    all, with `recheck`), of the chosen sources (by default those marked for fetching and not held)."""
    registry.require(country.code, "fetch")
    if country.folder != country.code:
        # The fetch job reads work/<country>/fetch.json: a work list kept elsewhere would never be fetched,
        # and one kept there would be another module's.
        raise ValueError(
            f"{country.code}'s sources keep their state in {country.folder}/: the fetch job cannot"
        )
    for key in ("approved_by", "basis"):
        if not (approval.get(key) or "").strip():
            raise ValueError(f"a fetch work list needs {key}")
    for source_id in sources or []:
        if country.sources[source_id].get("held"):
            raise ValueError(f"{source_id} is held: {country.sources[source_id]['held']}")
    chosen = sources or [s for s, m in country.sources.items() if m.get("fetch") and not m.get("held")]
    ledger = country.ledger()
    reviewed = left_out_by_review(country)
    items, left_out = [], {}
    for item_id, record in sorted(ledger.data["items"].items()):
        if record.get("source") not in chosen:
            continue
        stored = bool(record.get("stored"))
        reason = (
            "left out by the owner's list review"
            if record.get("url") in reviewed
            else "refused"
            if record.get("refused")
            else "no longer listed"
            if record.get("gone")
            else "stored, unchanged"
            if stored and not recheck and not _changed_since_fetch(record)
            else None
        )
        if reason:
            left_out[reason] = left_out.get(reason, 0) + 1
            continue
        stated = stated_bytes(record.get("listed") or {})
        known = None
        if stored:
            known = {
                "sha256": record.get("sha256"),
                "stored": record.get("stored"),
                **{
                    k: v
                    for k, v in (record.get("validators") or {}).items()
                    if k in ("etag", "last_modified")
                },
            }
        items.append(
            {
                "item": item_id,
                "key": item_key(item_id),
                "source": record["source"],
                "url": record["url"],
                "host": host_of(record["url"]),
                "type": record.get("type"),
                "expect": "html" if record["source"] in country.html_sources else "document",
                "stated_bytes": stated,
                "size_limit": size_limit(stated),
                "listed": record.get("listed"),
                "record_url": record.get("record_url"),
                "listing_url": record.get("listing_url"),
                "alternate_urls": record.get("alternate_urls"),
                "known": known,
            }
        )
    made = stamp(now())
    return {
        "id": made.replace(":", "").replace("-", ""),
        "made_at": made,
        "country": country.code,
        "approval": {**approval, "approved_at": approval.get("approved_at") or made},
        "delay": max(polite.LEAST_DELAY, float(approval.get("delay") or polite.LEAST_DELAY)),
        "sources": {
            s: {"file_hosts": country.sources[s]["file_hosts"], "windows": country.sources[s].get("windows")}
            for s in chosen
        },
        "items_total": len(items),
        "rechecks": sum(1 for i in items if i["known"]),
        "by_source": _count(i["source"] for i in items),
        "by_host": _count(i["host"] for i in items),
        "stated_bytes": sum(i["stated_bytes"] or 0 for i in items),
        "items_with_stated_size": sum(1 for i in items if i["stated_bytes"]),
        "left_out": left_out,
        "items": items,
    }


def pull_fetched(country: Country, store, log=print) -> dict:
    """What the cloud fetch of the current work list did, into the ledger (from the job's records only)."""
    from concurrent.futures import ThreadPoolExecutor

    prefix = f"work/{country.folder}/"
    worklist = json.loads(store.get(country.worklist))
    ledger = country.ledger()
    by_key = {item_key(item_id): item_id for item_id in ledger.data["items"]}
    done = [n.rsplit("/", 1)[-1] for n in store.list(f"{prefix}fetch-done/{worklist['id']}/")]
    with ThreadPoolExecutor(16) as pool:
        records = list(pool.map(lambda k: json.loads(store.get(f"{prefix}fetched/{k}.json")), done))
    counts = {"stored": 0, "already_stored": 0, "unchanged": 0, "empty": 0}
    for fetched in records:
        outcome = fetched["outcome"]
        record = ledger.data["items"].get(fetched["item"])
        if outcome == "empty":
            counts["empty"] += 1
            continue
        if record is None:
            continue
        counts[outcome] = counts.get(outcome, 0) + 1
        if outcome != "unchanged" or fetched.get("sha256") != record.get("sha256"):
            ledger.fetched(fetched["item"], fetched["sha256"], fetched["bytes"])
        record.update(
            {
                "stored": fetched["stored"],
                "format": fetched["suffix"].lstrip("."),
                "last_fetched": fetched["retrieved_at"],
                "validators": fetched.get("validators") or {},
            }
        )
        if fetched.get("final_url") and fetched["final_url"] != record["url"]:
            record["final_url"] = fetched["final_url"]
        if outcome == "already_stored":
            record["same_file_as"] = fetched.get("same_file_as")
            primary = ledger.data["items"].get(fetched.get("same_file_as") or "")
            if primary is not None and fetched["item"] not in primary.setdefault("other_sources", []):
                primary["other_sources"].append(fetched["item"])
        elif outcome == "unchanged":
            record["history"].append(
                {"at": fetched["retrieved_at"], "change": f"checked: unchanged ({fetched.get('how')})"}
            )
        record.pop("fetch_failed", None)
    failed = 0
    for name in store.list(f"{prefix}fetch-failed/"):
        key = name.rsplit("/", 1)[-1][: -len(".json")]
        record = ledger.data["items"].get(by_key.get(key, ""))
        if record is None or key in done:
            continue
        failure = json.loads(store.get(name))
        if failure.get("worklist") != worklist["id"]:
            continue
        if record.get("fetch_failed") != failure["reason"]:
            record["fetch_failed"] = failure["reason"]
            record["history"].append(
                {"at": failure["at"], "change": "fetch failed", "reason": failure["reason"]}
            )
        failed += 1
    stopped = []
    for name in store.list(f"{prefix}fetch-stopped/{worklist['id']}/"):
        stop = json.loads(store.get(name))
        stopped.append(stop["host"])
        for source_id in stop.get("sources", []):
            state = ledger.data["sources"].setdefault(source_id, {"source": source_id})
            state["last_fetch_outcome"] = f"stopped at {stop['at']} on {stop['host']}: {stop['reason']}"
    ledger.save()
    summary = {"worklist": worklist["id"], **counts, "failed": failed, "hosts_stopped": sorted(stopped)}
    log(json.dumps(summary))
    return summary


def push_held(country: Country, store, log=print) -> int:
    """The ledger, catalogues and kept listing runs mirrored to state/<country>/ in the bucket."""
    from ingestion import rwanda

    pushed = rwanda.push_held(store, log=log, staging=country.staging, country=country.code)
    rwanda.mirror_state(store, staging=country.staging, country=country.folder)
    there = set(store.list(f"state/{country.folder}/catalogue/"))
    for source_id in country.sources:
        for run in runs_of(country, source_id):
            for path in sorted(run.iterdir()):
                name = f"state/{country.folder}/{path.relative_to(country.staging)}"
                if name not in there:
                    kind = "application/gzip" if path.suffix == ".gz" else "application/json"
                    store.put(name, path.read_bytes(), kind)
    return pushed


def status(country: Country) -> list[dict]:
    ledger = country.ledger()
    rows = []
    for source_id, source in country.sources.items():
        state = ledger.source(source_id)
        records = [r for r in ledger.data["items"].values() if r.get("source") == source_id]
        rows.append(
            {
                "source": source_id,
                "wave": source.get("wave"),
                "held": source.get("held"),
                "last_checked_at": state.get("last_checked_at"),
                "outcome": state.get("last_check_outcome"),
                "due": ledger.due(source_id, source["cadence"]),
                "items": sum(1 for r in records if not r.get("gone")),
                "no_longer_listed": sum(1 for r in records if r.get("gone")),
                "refused": sum(1 for r in records if r.get("refused")),
                "stored": sum(1 for r in records if r.get("stored")),
                "kept_runs": len(runs_of(country, source_id)),
            }
        )
    return rows


# --- the command ----------------------------------------------------------------------------------


def main(country: Country, argv=None) -> int:
    parser = argparse.ArgumentParser(prog=f"python -m ingestion.countries.{country.code}")
    sub = parser.add_subparsers(dest="command", required=True)
    cat = sub.add_parser("catalogue", help="read a source's listing into the ledger (no downloads)")
    cat.add_argument("source", choices=[*country.sources, "all"])
    cat.add_argument("--delay", type=float, default=polite.LEAST_DELAY)
    cat.add_argument("--force", action="store_true", help="check even if not due")
    cat.add_argument(
        "--budget", type=int, help="record pages a reader may read this run (its own default otherwise)"
    )
    again = sub.add_parser("reparse", help="read a source's kept answers again (no network)")
    again.add_argument("source", choices=[*country.sources, "all"])
    sub.add_parser("status")
    work = sub.add_parser("fetch-worklist", help="the fetch job's work list (operator's approval)")
    work.add_argument("--approved-by", required=True)
    work.add_argument("--basis", required=True)
    work.add_argument("--source", action="append")
    work.add_argument("--recheck", action="store_true")
    work.add_argument("--local-only", action="store_true")
    sub.add_parser("pull-fetched")
    sub.add_parser("push-held")
    args = parser.parse_args(argv)

    def log(message: str) -> None:
        print(message, flush=True)

    if args.command == "status":
        for row in status(country):
            print(json.dumps(row, ensure_ascii=False))
        return 0
    if args.command == "reparse":
        for source_id in list(country.sources) if args.source == "all" else [args.source]:
            if runs_of(country, source_id):
                print(json.dumps(reparse(country, source_id, log=log), ensure_ascii=False))
        print(json.dumps(flag_duplicates(country)))
        return 0
    if args.command == "catalogue":
        if args.delay < polite.LEAST_DELAY:
            parser.error(f"--delay must be at least {polite.LEAST_DELAY:.0f} seconds")
        if args.source != "all" and country.sources[args.source].get("held"):
            parser.error(f"{args.source} is held: {country.sources[args.source]['held']}")
        ledger = country.ledger()
        chosen = (
            [s for s in country.sources if not country.sources[s].get("held")]
            if args.source == "all"
            else [args.source]
        )
        code = 0
        for source_id in chosen:
            if not args.force and not ledger.due(source_id, country.sources[source_id]["cadence"]):
                print(f"{source_id}: not due until {ledger.source(source_id).get('next_due')}")
                continue
            summary = catalogue(country, source_id, args.delay, budget=args.budget, log=log)
            print(json.dumps(summary, ensure_ascii=False), flush=True)
            code = code or (0 if summary["outcome"] == "ok" else 2)
        print(json.dumps(flag_duplicates(country)))
        return code
    from ingestion import corpus_store

    if args.command == "fetch-worklist":
        print(json.dumps(flag_duplicates(country)))
        worklist = fetch_worklist(
            country, {"approved_by": args.approved_by, "basis": args.basis}, args.source, args.recheck
        )
        local = country.staging / "work" / "fetch.json"
        local.parent.mkdir(parents=True, exist_ok=True)
        body = json.dumps(worklist, ensure_ascii=False)
        local.write_text(body + "\n")
        if not args.local_only:
            store = corpus_store.open_store()
            push_held(country, store)
            store.put(country.worklist, body.encode(), "application/json", replace=True)
        print(
            json.dumps(
                {k: v for k, v in worklist.items() if k not in ("items", "sources")}, ensure_ascii=False
            )
        )
        return 0
    store = corpus_store.open_store()
    if args.command == "pull-fetched":
        pull_fetched(country, store, log=log)
        print(json.dumps(flag_duplicates(country)))
        push_held(country, store, log=log)
        return 0
    print(json.dumps({"stored": push_held(country, store, log=log)}))
    return 0


if __name__ == "__main__":
    sys.exit(2)  # run through a country module: python -m ingestion.countries.<code>
