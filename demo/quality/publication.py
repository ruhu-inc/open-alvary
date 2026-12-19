"""Shadow selection for one synthetic work. No live publisher calls."""

from dataclasses import asdict, dataclass

from .continuity import Closed, digest


@dataclass(frozen=True)
class Reading:
    document: str
    version: str
    language: str
    component: str
    binding: str
    rank: int
    state: str = "approved"
    pages: str = ""
    parents: tuple = ()
    verified: bool = True

    def bound(self):
        return digest([self.version, self.language, self.component, self.binding])

    @property
    def scope(self):
        return self.language + "/" + self.component


def visible(p, work):
    if ("publication", digest(work)) in p.blocked:
        return {}
    return p.selections.get(digest(work), {})


def publish(log, work, op, expected, readings, *, details="X", choice=None, complete=True, record=True):
    """Compare all signatures together. A waiting edit cannot supply new signed content."""
    p = log.snapshot()
    subject = digest(work)
    records = {r.document: r for r in readings}
    if len(records) != len(readings) or not complete:
        raise Closed("Incomplete cohort")
    command = digest(
        [work, expected, sorted((d, asdict(r)) for d, r in records.items()), details, choice, record]
    )
    if ("publication", subject) in p.blocked:
        raise Closed("Denied")
    if op in p.receipts:
        with log.transaction() as db:
            import json

            old = json.loads(db.execute("select body from decisions where op=?", (op,)).fetchone()[0])
            if old.get("command") != command:
                raise Closed("Conflicting replay")
        return p.receipts[op]
    if p.head != expected:
        raise Closed("Recompare")
    before = visible(p, work)
    existing = before.get("support", {})
    if set(existing) - records.keys():
        raise Closed("Missing document")
    support = {}
    for doc, r in sorted(records.items()):
        if r.state in {"revoked", "held", "unsafe"} or not record:
            continue
        if r.state not in {"approved", "waiting"}:
            raise Closed("Unknown decision")
        if r.state == "waiting" or not r.verified:
            if doc in existing:
                support[doc] = existing[doc]
            continue
        if not r.version or not r.language or not r.component:
            raise Closed("No expression")
        support[doc] = {
            "version": r.version,
            "scope": r.scope,
            "binding": r.bound(),
            "rank": r.rank,
            "pages": r.pages,
            "parents": list(r.parents),
        }
    versions = {}
    groups = {}
    for candidate in support.values():
        v = candidate["version"]
        if versions.setdefault(v, candidate["binding"]) != candidate["binding"]:
            raise Closed("Conflicting expression")
        groups.setdefault(candidate["scope"], {})[v] = candidate["rank"]
    overrides = dict(before.get("overrides", {}))
    if choice:
        scope, v = choice
        if v not in groups.get(scope, {}):
            raise Closed("Unsafe choice")
        overrides[scope] = v
    defaults = {}
    for scope, rank in groups.items():
        selected = overrides.get(scope)
        prev = before.get("default", {}).get(scope)
        defaults[scope] = selected if selected in rank else max(rank, key=lambda v: (rank[v], v == prev, v))
    snapshot = {
        "support": support,
        "versions": versions,
        "default": defaults,
        "overrides": overrides,
        "record": record,
        "details": digest(details) if record else None,
    }
    changes = []
    old = before.get("versions", {})
    for kind, new, gone in [("withdraw", old, versions), ("publish", versions, old)]:
        for v in sorted(new.keys() - gone.keys()):
            changes.append({"key": kind + ":" + v, "version": v, "binding": new[v]})
    if any(old[v] != versions[v] for v in old.keys() & versions.keys()):
        raise Closed("Version reassigned")
    if before and before["record"] != record:
        for key in (("restore:" if record else "remove:") + subject, "coverage:" + digest([op, subject])):
            changes.append({"key": key, "version": None, "binding": None})
    elif record and before and before["details"] != snapshot["details"]:
        changes.append({"key": "details:" + subject, "version": None, "binding": None})
    return log.append(
        op,
        "activate",
        expected=expected,
        subject=subject,
        snapshot=snapshot,
        changes=changes,
        command=command,
    )


def comparison(p, work, doc, permitted):
    row = visible(p, work).get("support", {}).get(doc)
    if not row or row["version"] not in permitted:
        return None
    parents = row["parents"]
    if len(parents) != 1 or parents[0] not in permitted:
        return None
    return parents[0], row["version"]
