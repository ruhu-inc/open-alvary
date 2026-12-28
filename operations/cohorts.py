"""Cohorts: one named slice of the catalogue opens, and is reversed, on its own (S5 M8, AR04).

A cohort is identified by family, language, edition, rule revision, data generation, interface and
capability, and pins the exact versions it covers by their bytes. One account proposes it and another
approves it; a revision is written once.

The selection is a pointer: which revision of a cohort is in use, with a generation. Every switch and
reversal names the generation it saw (the fence), so two operators, or one run restarted, cannot both
move it. A release that already moved a cohort is answered from the log, and does nothing again.

Reversing a cohort moves its pointer only. No shared data is restored, no ID changes, and nothing that
is withheld comes back: whether a pinned version may be served is asked again of the catalogue at every
read (``enabled``), so a source withdrawn while a cohort is being reversed is denied in the cohort that
stays and in the one that goes back, alike. A switch is refused when a pinned version is not available
as approved; a reversal never is, since it only takes away.

The website reads it (api.site.opened): dated wording and coverage statements open for the editions a
cohort in use pins, and for no other. Both are also switched off in code until the owner's decision.
"""

import argparse
import hashlib
import json
import sys
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text

from operations.dated_reviews import HASH, UUID4, Refused, _service, _two_accounts

COHORT_ID = rf"^coh_{UUID4}$"
NAMES = ("cohort", "cohort_selection", "cohort_switch_log")
INTERFACES = Literal["site", "api", "tools", "search", "workbench"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class MemberIn(Record):
    """One printed edition of one record, by its bytes."""

    work: str = Field(min_length=1, max_length=160)
    language: str = Field(min_length=2, max_length=35)
    version: str = Field(min_length=1, max_length=160)
    content_hash: str = Field(pattern=HASH)


class CohortIn(Record):
    id: str = Field(pattern=COHORT_ID)
    revision: int = Field(ge=1)
    family: str = Field(min_length=1, max_length=100)
    language: str = Field(min_length=2, max_length=35)
    edition: str = Field(min_length=1, max_length=100)
    rule_revision: str = Field(min_length=1, max_length=100)
    data_generation: str = Field(min_length=1, max_length=200)
    interface: INTERFACES
    capability: str = Field(pattern=r"^[a-z][a-z0-9_]{1,60}$")
    members: tuple[MemberIn, ...] = Field(min_length=1, max_length=5000)
    proposed_by: str = Field(min_length=1, max_length=200)
    approved_by: str = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def consistent(self):
        _two_accounts(self.proposed_by, self.approved_by)
        if any(m.language != self.language for m in self.members):
            raise ValueError("a cohort is of one language: every pinned version is in it")
        if len({m.version for m in self.members}) != len(self.members):
            raise ValueError("a version is pinned once")
        return self

    def definition(self) -> dict:
        body = json.loads(self.model_dump_json(exclude={"proposed_by", "approved_by"}))
        body["members"] = sorted(body["members"], key=lambda m: m["version"])
        return body


class CohortFile(Record):
    cohorts: tuple[CohortIn, ...] = ()


def _hash(body: dict) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _tables(conn) -> dict[str, str]:
    from changes.record import namespace

    ns = namespace(conn)
    return {name: ns.qualified(conn, "corpus", name) for name in NAMES}


def _open(conn, *, write: bool) -> dict[str, str]:
    from api.store import check_legacy_authority

    if conn.dialect.name != "postgresql":
        raise Refused("Cohorts are stored in the PostgreSQL catalogue.")
    check_legacy_authority(conn, write=write)
    t = _tables(conn)
    if conn.scalar(text("SELECT to_regclass(:t)"), {"t": t["cohort"]}) is None:
        raise Refused("The catalogue has no cohort tables yet: migrate it first.")
    return t


def stage(engine, file: CohortFile) -> dict:
    """Write each revision once, all or none. Staging puts nothing in use."""
    report = {"added": 0, "unchanged": 0}
    with engine.begin() as conn:
        t = _open(conn, write=True)
        for c in file.cohorts:
            _lock(conn, c.id)
            body = c.definition()
            held = dict(
                conn.execute(
                    text(f"SELECT revision, definition_hash FROM {t['cohort']} WHERE cohort_id = :id"),
                    {"id": c.id},
                ).all()
            )
            if c.revision in held:
                if held[c.revision] != _hash(body):
                    raise Refused(f"{c.id} revision {c.revision} is recorded: it is not edited")
                report["unchanged"] += 1
                continue
            if c.revision != max(held, default=0) + 1:
                raise Refused(f"{c.id}: the next revision is {max(held, default=0) + 1}")
            conn.execute(
                text(
                    f"INSERT INTO {t['cohort']} (cohort_id, revision, definition, definition_hash, proposed_by,"
                    " approved_by) VALUES (:id, :rev, CAST(:body AS jsonb), :h, :by, :ok)"
                ),
                {"id": c.id, "rev": c.revision, "body": json.dumps(body, ensure_ascii=False), "h": _hash(body),
                 "by": c.proposed_by, "ok": c.approved_by},
            )  # fmt: skip
            report["added"] += 1
    return report


def _lock(conn, cohort_id: str) -> None:
    conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": "open_alvary.cohort." + cohort_id})


def _available(service, member: dict) -> bool:
    """Whether this exact edition may be served now: public in the catalogue (a version of a record out
    of public view is not), with the bytes that were pinned. Asked each time, never remembered."""
    from api.catalogue import SourceUnavailable

    try:
        edition, _, _ = service.version(member["version"])
    except SourceUnavailable:
        return False
    return (edition.source_id, edition.language, edition.content_hash) == (
        member["work"], member["language"], member["content_hash"],
    )  # fmt: skip


def _by_its_rules(service, member: dict, rule_revision: str) -> bool:
    """Whether the structure rules a cohort names are the ones this code reads the member's family by. Rules
    that changed since the cohort was approved have another name, and a cohort approved under them is new."""
    from workbench.structure import rules_for

    _, source, _ = service.version(member["version"])
    return rules_for({"jurisdiction": source.jurisdiction_id, "type": source.document_type}) == rule_revision


def _state(conn, t, cohort_id: str):
    return conn.execute(
        text(
            f"SELECT revision, state, generation FROM {t['cohort_selection']} WHERE cohort_id = :id FOR UPDATE"
        ),
        {"id": cohort_id},
    ).one_or_none()


def _replayed(conn, t, cohort_id: str, release: str, action: str, revision: int | None):
    """What this release already did to this cohort, if it did: answered again, done once."""
    done = conn.execute(
        text(
            f"SELECT revision, result FROM {t['cohort_switch_log']} WHERE cohort_id = :id AND release = :r"
            " AND action = :a"
        ),
        {"id": cohort_id, "r": release, "a": action},
    ).one_or_none()
    if done is None:
        return None
    if revision is not None and done.revision != revision:
        raise Refused(f"{release} already moved {cohort_id} to revision {done.revision}")
    return done.result | {"replayed": True}


def _move(conn, t, cohort_id, release, action, by, held, revision, state, result) -> dict:
    generation = (held.generation if held else 0) + 1
    result = {"cohort": cohort_id, "revision": revision, "state": state, "generation": generation, **result}
    conn.execute(
        text(
            f"INSERT INTO {t['cohort_selection']} (cohort_id, revision, state, generation, switched_by)"
            " VALUES (:id, :rev, :state, :g, :by) ON CONFLICT (cohort_id) DO UPDATE SET revision = :rev,"
            " state = :state, generation = :g, switched_by = :by, switched_at = statement_timestamp()"
        ),
        {"id": cohort_id, "rev": revision, "state": state, "g": generation, "by": by},
    )
    before = {"revision": held.revision, "state": held.state, "generation": held.generation} if held else None
    _log(conn, t, cohort_id, generation, release, action, revision, before, result, by)
    return result | {"replayed": False}


def _log(conn, t, cohort_id, generation, release, action, revision, before, result, by) -> None:
    conn.execute(
        text(
            f"INSERT INTO {t['cohort_switch_log']} (cohort_id, generation, release, action, revision, before,"
            " result, acted_by) VALUES (:id, :g, :r, :a, :rev, CAST(:before AS jsonb), CAST(:result AS jsonb), :by)"
        ),
        {"id": cohort_id, "g": generation, "r": release, "a": action, "rev": revision,
         "before": json.dumps(before), "result": json.dumps(result), "by": by},
    )  # fmt: skip


def _named(release: str, by: str) -> None:
    if not release.strip() or not by.strip():
        raise Refused("Name the release and who acts.")


def switch(engine, cohort_id: str, *, revision: int, release: str, expected_generation: int, by: str) -> dict:
    """Put one revision of one cohort in use. Refused unless the pointer is at the generation the caller
    saw, and unless every pinned version is available as approved now. Which version is not, is not
    said: it may be one the public cannot be told of."""
    _named(release, by)
    with engine.begin() as conn:
        t = _open(conn, write=True)
        _lock(conn, cohort_id)
        if done := _replayed(conn, t, cohort_id, release, "switch", revision):
            return done
        held = _state(conn, t, cohort_id)
        _fence(cohort_id, held, expected_generation)
        row = conn.execute(
            text(
                f"SELECT definition, definition_hash FROM {t['cohort']} WHERE cohort_id = :id AND revision = :r"
            ),
            {"id": cohort_id, "r": revision},
        ).one_or_none()
        if row is None:
            raise Refused(f"{cohort_id} revision {revision} is not recorded")
        service = _service(conn)
        if not all(_available(service, m) for m in row.definition["members"]):
            raise Refused(f"{cohort_id}: a version it pins is not available as approved")
        rules = row.definition["rule_revision"]
        if not all(_by_its_rules(service, m, rules) for m in row.definition["members"]):
            raise Refused(f"{cohort_id}: {rules} are not the rules its texts are read by here")
        return _move(conn, t, cohort_id, release, "switch", by, held, revision, "active",
                     {"definition_hash": row.definition_hash, "members": len(row.definition["members"])})  # fmt: skip


def reverse(engine, cohort_id: str, *, release: str, expected_generation: int, by: str) -> dict:
    """Take back the last switch of this cohort, and of no other: the pointer returns to the revision in
    use before it, or to none. Never refused for what is withheld, since reversing only takes away; how
    many pinned versions of the revision returned to are withheld now is reported, and they stay denied."""
    _named(release, by)
    with engine.begin() as conn:
        t = _open(conn, write=True)
        _lock(conn, cohort_id)
        if done := _replayed(conn, t, cohort_id, release, "reverse", None):
            return done
        held = _state(conn, t, cohort_id)
        if held is None or held.state != "active":
            raise Refused(f"{cohort_id} is not in use")
        _fence(cohort_id, held, expected_generation)
        last = conn.execute(
            text(
                f"SELECT action, before FROM {t['cohort_switch_log']} WHERE cohort_id = :id AND generation = :g"
            ),
            {"id": cohort_id, "g": held.generation},
        ).one()
        if last.action != "switch":
            raise Refused(f"{cohort_id}: its last switch is reversed already; switch forward instead")
        before = last.before
        if before is None or before["state"] != "active":
            return _move(
                conn, t, cohort_id, release, "reverse", by, held, held.revision, "reversed", {"withheld": 0}
            )
        members = conn.execute(
            text(f"SELECT definition FROM {t['cohort']} WHERE cohort_id = :id AND revision = :r"),
            {"id": cohort_id, "r": before["revision"]},
        ).scalar_one()["members"]
        service = _service(conn)
        withheld = sum(not _available(service, m) for m in members)
        return _move(conn, t, cohort_id, release, "reverse", by, held, before["revision"], "active",
                     {"withheld": withheld})  # fmt: skip


def _fence(cohort_id: str, held, expected_generation: int) -> None:
    now = held.generation if held else 0
    if expected_generation != now:
        raise Refused(f"{cohort_id} is at generation {now}, not {expected_generation}: read it again")


def enabled(service, *, capability: str, interface: str, version: str) -> bool:
    """Whether this capability is open on this interface for this exact version, now: a cohort in use
    pins it, and the catalogue still serves it as pinned. Anything else is no."""
    conn = service.repository.connection
    if conn.dialect.name != "postgresql":
        return False
    t = _tables(conn)
    if conn.scalar(text("SELECT to_regclass(:t)"), {"t": t["cohort"]}) is None:
        return False
    rows = conn.execute(
        text(
            f"SELECT m.value FROM {t['cohort_selection']} s JOIN {t['cohort']} c USING (cohort_id, revision)"
            " CROSS JOIN LATERAL jsonb_array_elements(c.definition -> 'members') m"
            " WHERE s.state = 'active' AND c.definition ->> 'capability' = :c"
            " AND c.definition ->> 'interface' = :i AND m.value ->> 'version' = :v"
        ),
        {"c": capability, "i": interface, "v": version},
    ).all()
    return any(_available(service, row.value) for row in rows)


class Opened:
    """The versions one capability is open for on one interface, asked one at a time (``version in opened``)
    and once each: made for one answer and never kept, so a switch or a withdrawal shows at the next read."""

    def __init__(self, service, capability: str, interface: str):
        self._asked = (service, capability, interface)
        self._known: dict[str, bool] = {}

    def __contains__(self, version) -> bool:
        if version not in self._known:
            service, capability, interface = self._asked
            self._known[version] = version is not None and enabled(
                service, capability=capability, interface=interface, version=version
            )
        return self._known[version]


def evidence(engine, cohort_id: str) -> dict:
    """What the catalogue itself can say for a cohort's private release record: each definition with
    its hash and who proposed and approved it, the pointer, and every switch and reversal in order. The
    rest of the record (commits, artefact digests, test results, cost, owners) is the release's to add."""
    with engine.connect() as conn:
        t = _open(conn, write=False)
        revisions = conn.execute(
            text(
                f"SELECT revision, definition, definition_hash, proposed_by, approved_by FROM {t['cohort']}"
                " WHERE cohort_id = :id ORDER BY revision"
            ),
            {"id": cohort_id},
        ).all()
        pointer = conn.execute(
            text(f"SELECT revision, state, generation FROM {t['cohort_selection']} WHERE cohort_id = :id"),
            {"id": cohort_id},
        ).one_or_none()
        log = conn.execute(
            text(
                f"SELECT generation, release, action, revision, before, result, acted_by FROM"
                f" {t['cohort_switch_log']} WHERE cohort_id = :id ORDER BY generation"
            ),
            {"id": cohort_id},
        ).all()
    return {
        "cohort": cohort_id,
        "revisions": [dict(r._mapping) for r in revisions],
        "pointer": dict(pointer._mapping) if pointer else None,
        "log": [dict(r._mapping) for r in log],
    }


# Served-destination comparison (releases-and-operations: "compare served destinations").
REFUSED = 400


def observed(response) -> dict:
    """One served answer, reduced to what a comparison needs: its status, every identifier it carries,
    and a hash of its body."""
    ids: set[str] = set()

    def walk(value, key=""):
        if isinstance(value, dict):
            for k, v in value.items():
                walk(v, k)
        elif isinstance(value, list):
            for v in value:
                walk(v, key)
        elif isinstance(value, str) and (key == "id" or key.endswith("_id") or key.endswith("_ids")):
            ids.add(f"{key}={value}")

    try:
        body = response.json()
    except ValueError:
        body = None
    walk(body)
    return {"status": response.status_code, "ids": sorted(ids),
            "body": hashlib.sha256(response.content).hexdigest()}  # fmt: skip


def compare_destinations(before: dict[str, dict], after: dict[str, dict], *, expected=(), opens=()) -> dict:
    """Two sets of served answers to the same probes. It does not pass when an answer that was refused
    is served and the release did not name it as what the cohort opens (access revived), when a served
    answer carries other identifiers, when a probe has no answer, or when an answer is lost or changed
    that the release did not say it would change."""
    blocking, changed, same = [], [], 0
    for name, old in sorted(before.items()):
        new = after.get(name)
        if new is None:
            blocking.append({"probe": name, "why": "no answer"})
        elif old["status"] >= REFUSED and new["status"] < REFUSED:
            if name in opens:
                changed.append(name)
            else:
                blocking.append({"probe": name, "why": "access revived"})
        elif old["status"] < REFUSED and new["status"] < REFUSED and old["ids"] != new["ids"]:
            blocking.append({"probe": name, "why": "identifiers changed"})
        elif old == new or (old["status"] == new["status"] >= REFUSED):
            same += 1  # a refusal is its status: its body may carry the request's own reference
        elif name in expected:
            changed.append(name)
        else:
            blocking.append({"probe": name, "why": "lost" if new["status"] >= REFUSED else "changed"})
    blocking += [{"probe": name, "why": "not compared"} for name in sorted(set(after) - set(before))]
    return {"passes": not blocking, "blocking": blocking, "changed": changed, "same": same}


def main(argv=None) -> int:
    """``python -m operations.cohorts``: record a cohort's definition, look at it, switch it and take the
    switch back. Each switch and reversal names the generation ``show`` gave, so nothing moves unseen."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    staging = commands.add_parser("stage", help="record the definitions in a file; puts nothing in use")
    staging.add_argument("file")
    commands.add_parser("show", help="one cohort's revisions, pointer and log").add_argument("cohort")
    for name, about in (("switch", "put one revision in use"), ("reverse", "take back the last switch")):
        move = commands.add_parser(name, help=about)
        move.add_argument("cohort")
        if name == "switch":
            move.add_argument("--revision", type=int, required=True)
        move.add_argument(
            "--release", required=True, help="the release this belongs to; done once per release"
        )
        move.add_argument("--generation", type=int, required=True, help="the pointer's generation, from show")
        move.add_argument("--by", required=True, help="who acts")
    args = parser.parse_args(argv)
    from api.store import engine_for

    try:
        engine = engine_for()
        if args.command == "stage":
            with open(args.file, encoding="utf-8") as handle:
                report = stage(engine, CohortFile.model_validate_json(handle.read()))
        elif args.command == "show":
            report = evidence(engine, args.cohort)
            if not report["revisions"]:
                raise Refused(f"{args.cohort} is not recorded")
        elif args.command == "switch":
            report = switch(engine, args.cohort, revision=args.revision, release=args.release,
                            expected_generation=args.generation, by=args.by)  # fmt: skip
        else:
            report = reverse(engine, args.cohort, release=args.release, expected_generation=args.generation,
                             by=args.by)  # fmt: skip
    except Refused as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
