"""S2 M7 steps 2-3, Antigravity's findings (AG-M7S23-01..05): each history ends where a full run ends.

Each test runs one history on two catalogues: one as the publish job runs (bounded where the plan allows),
the other with ``full=True``, and compares them after every run (test_m7_bounded_matches_full.Pair).
"""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from test_m7_bounded_matches_full import Pair
from test_publish import EVIDENCE, TEXT_DECISION, named_judgment, public_records, rwanda_law
from test_publish import both_decisions as both_decisions  # noqa: F401
from test_publish import decisions as decisions  # noqa: F401

from operations import publish
from schema.record import Identity, Place, Reference, Relation, Status


def relating(kind, target, **changes):
    return rwanda_law(
        relations=(Relation(kind=kind, target=Reference(citation=target, work_uri=target)),), **changes
    )


def test_ce1a_a_public_work_citing_a_work_published_later_gets_its_link(both_decisions, tmp_path):  # noqa: F811
    pair = Pair(tmp_path)
    pair.each(lambda c, s: c.add("rw-doc-a", "rw-law-a", record=relating("cites", "rw-law-b")))
    pair.each(lambda c, s: c.add("rw-doc-c", "rw-law-c", words="Other.", raw="8" * 64))
    pair.run("first")
    pair.each(lambda c, s: c.add("rw-doc-b", "rw-law-b", words="Cited.", raw="9" * 64))
    pair.run("b published")
    assert "link-rw-law-a-cites-rw-law-b" in pair.links()
    pair.run("again")


def test_ce1b_an_inverse_relation_from_a_public_work_gets_its_link(both_decisions, tmp_path):  # noqa: F811
    pair = Pair(tmp_path)
    pair.each(lambda c, s: c.add("rw-doc-t", "rw-treaty-t", record=relating("domesticated_by", "rw-act-b")))
    pair.run("first")
    pair.each(lambda c, s: c.add("rw-doc-b", "rw-act-b", words="Domesticating.", raw="9" * 64))
    pair.run("b published")
    assert "link-rw-act-b-domesticates-rw-treaty-t" in pair.links()
    pair.run("again")


def test_ce7_a_link_from_another_country_is_made_when_its_target_is_published(both_decisions, tmp_path):  # noqa: F811
    publish.decide("ke", "Ada Reviewer", 12, [], "", "")
    publish.decide_text("ke", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    kenya = relating(
        "cites",
        "rw-law-2",
        place=Place(code="ke", name="Kenya", level="national"),
        identity=Identity(family="legislation", type="law", work_uri="/akn/ke/act/2026/9", title="Act"),
    )
    pair = Pair(tmp_path)
    pair.each(lambda c, s: c.add("ke-doc-1", "ke-law-1", jurisdiction="ke", record=kenya, raw="6" * 64))
    pair.each(lambda c, s: c.add("rw-doc-1", "rw-law-1", words="Rwanda one.", raw="5" * 64))
    pair.run("first")
    pair.each(lambda c, s: c.add("rw-doc-2", "rw-law-2", words="Rwanda two.", raw="4" * 64))
    pair.run("rw-law-2 published")
    pair.run("the link: its target exists now")
    assert "link-ke-law-1-cites-rw-law-2" in pair.links()
    pair.run("again")


def test_ce4_a_checked_status_cleared_is_published_as_cleared(both_decisions, tmp_path):  # noqa: F811
    pair = Pair(tmp_path)
    checked = {"legal_status": "repealed", "as_of": "2026-12-01", "note": None, "evidence_url": None}
    pair.each(lambda c, s: c.add("rw-doc-1", "rw-law-1", status=checked | {"created_at": datetime.now(UTC)}))
    pair.run("first")
    pair.run("settled")
    pair.each(lambda c, s: c.docs["rw-doc-1"].pop("status"))
    pair.run("status cleared")
    assert pair.status("rw-law-1") != "repealed"


def test_ce5_an_expired_rights_review_on_a_record_alone_is_refreshed(both_decisions, tmp_path):  # noqa: F811
    pair = Pair(tmp_path)
    pair.each(
        lambda c, s: c.add("rw-doc-1", "rw-law-1", record=named_judgment())
    )  # no text decision covers it
    pair.each(lambda c, s: c.add("rw-doc-2", "rw-law-2", words="Two.", raw="3" * 64))
    pair.run("first")

    def expire(c, s):
        corpus = s.load()
        corpus.rights = [
            r.model_copy(update={"expires_at": datetime.now(UTC) - timedelta(days=1)}) if r.source_id == "rw-law-1"
            else r
            for r in corpus.rights
        ]  # fmt: skip
        s.save(corpus)

    pair.each(expire)
    pair.run("expired")
    assert pair.expired("rw-law-1") == [False, False]


def test_p4_counts_the_country_not_the_planned_works(both_decisions, tmp_path):  # noqa: F811
    """AG-M7S23-05 (M5): six documents leaving of sixty public is within the limit; of six it is not."""
    pair = Pair(tmp_path)
    for n in range(60):
        pair.each(
            lambda c, s, n=n: c.add(f"rw-doc-{n}", f"rw-law-{n}", words=f"Law {n}.", raw=f"{n % 10}" * 64)
        )
    pair.run("first")
    for n in range(6):
        pair.each(lambda c, s, n=n: c.docs.pop(f"rw-doc-{n}"))
    assert pair.run("six leave") == ("ok",)


def test_every_module_a_run_loads_is_in_its_rules_digest():
    """AG-M7S23-02: a deploy that changes any code a run ran makes the next run full. Read in a fresh
    interpreter (tests/m7_rule_probe.py): this one has loaded what other tests needed."""
    import subprocess

    probe = Path(__file__).with_name("m7_rule_probe.py")
    out = subprocess.run([sys.executable, str(probe)], capture_output=True, text=True, check=True).stdout
    loaded = {line for line in out.splitlines() if line.endswith(".py")}
    hashed = set(publish.rule_files())
    assert {"operations/publish.py", "workbench/structure.py"} <= loaded
    assert loaded <= hashed, sorted(loaded - hashed)
    for name in ("workbench/structure.py", "workbench/publication.py", "schema/jurisdictions.json"):
        assert name in hashed


def test_a_deploy_of_any_hashed_file_makes_the_next_run_full(both_decisions, tmp_path, monkeypatch):  # noqa: F811
    pair = Pair(tmp_path)
    pair.each(lambda c, s: c.add("rw-doc-1", "rw-law-1"))
    pair.run("first")
    assert pair.run("quiet") == ("ok",) and pair.last_scope()["bounded"] is True
    real = publish._file_digest
    monkeypatch.setattr(
        publish, "_file_digest", lambda path: "changed" if path.name == "structure.py" else real(path)
    )
    pair.run("deployed")
    assert pair.last_scope() == {
        "bounded": False,
        "why": "the decisions or the rules changed since the last run",
    }


def test_a_bounded_run_is_full_again_after_a_week_without_one(both_decisions, tmp_path, monkeypatch):  # noqa: F811
    pair = Pair(tmp_path)
    pair.each(lambda c, s: c.add("rw-doc-1", "rw-law-1"))
    pair.run("first")
    pair.run("quiet")
    assert pair.last_scope()["bounded"] is True
    monkeypatch.setattr(publish, "FULL_EVERY", timedelta(0))
    pair.run("a week on")
    assert pair.last_scope()["bounded"] is False
    assert pair.last_scope()["why"].startswith("no full reconciliation in the last")


def test_a_status_in_force_then_repealed_through_the_details_alone(both_decisions, tmp_path):  # noqa: F811
    pair = Pair(tmp_path)
    pair.each(lambda c, s: c.add("rw-doc-1", "rw-law-1", record=rwanda_law(status=Status(legal="in_force"))))
    pair.run("first")
    pair.each(
        lambda c, s: c.docs["rw-doc-1"].update(status={"legal_status": "repealed", "as_of": "2026-12-01"})
    )
    pair.run("checked repealed, created_at unknown")
    assert pair.status("rw-law-1") == "repealed"


def test_a_withheld_work_the_change_log_still_names_is_not_counted_as_out_of_date(
    both_decisions, tmp_path, monkeypatch
):  # noqa: F811
    """AG-M7S23-05 (M7): a record whose names are withheld that the change log still names comes down
    (still_naming), and its waiting edit is a recorded reason, not a sign of a wrong collection, as in a full
    run: six other edits of sixty public works are within the limit, seven would not be. Today the work is
    withheld already when its approvals are read (read_approvals: names_withheld), so the bounded run's
    copy of still_naming's withheld works into the country's reading is a guard this does not isolate."""
    from test_publish import edit

    pair = Pair(tmp_path)
    for n in range(60):
        pair.each(
            lambda c, s, n=n: c.add(f"rw-doc-{n}", f"rw-law-{n}", words=f"Law {n}.", raw=f"{n % 10}" * 64)
        )
    pair.each(
        lambda c, s: c.add(
            "rw-case",
            "rw-case",
            words="A judgment.",
            raw="c" * 64,
            record=named_judgment(True),
            anonymisation="partial",
        )
    )
    pair.each(lambda c, s: c.add("rw-case-op", "rw-case", words="An opinion.", raw="d" * 64, role="opinion"))
    pair.run("first")
    pair.run("settled")
    # The change log (PostgreSQL's) still tells an event naming the party: told_of, as changes.feed gives it.
    monkeypatch.setattr(
        publish,
        "told_by",
        lambda store: lambda works: {"rw-case": {"words": ["Ada Bello appealed."], "links": []}},
    )
    pair.each(lambda c, s: edit(c, "rw-case-op", "An opinion, edited."))
    for n in range(6):
        pair.each(lambda c, s, n=n: edit(c, f"rw-doc-{n}", "An unapproved draft."))
    assert pair.run("named in the log, and seven edits") == ("ok",)
    assert "rw-case" not in public_records(pair.sides[0][1])


def test_a_published_link_no_approval_states_is_withdrawn(both_decisions, tmp_path):  # noqa: F811
    """A reviewed link stored between two approved works (an older run's, or written outside a run) that
    neither approval states comes down, kept unchecked, as a full run withdraws it."""
    from schema.models import Amendment

    pair = Pair(tmp_path)
    pair.each(lambda c, s: c.add("rw-doc-a", "rw-law-a"))
    pair.each(lambda c, s: c.add("rw-doc-b", "rw-law-b", words="Other.", raw="8" * 64))
    pair.run("first")

    def stale(c, s):
        corpus = s.load()
        corpus.amendments.append(Amendment(
            id="link-rw-law-a-cites-rw-law-b", source_id="rw-law-a", target_source_id="rw-law-b", kind="cites",
            evidence_url="https://example.org/a", verified=True,
        ))  # fmt: skip
        s.save(corpus)

    pair.each(stale)
    pair.run("a link nobody states")
    assert "link-rw-law-a-cites-rw-law-b" not in pair.links()


def test_f01_a_link_from_abroad_cites_its_works_new_official_link(both_decisions, tmp_path):  # noqa: F811
    """AG-M7S23F-01: ke-law-b states amended_by rw-law-a; rw-law-a's official link changes alone. Kenya
    publishes before Rwanda, so the link is rebuilt one run later, in a bounded run as in a full one."""
    from schema.record import Publication

    publish.decide("ke", "Ada Reviewer", 12, [], "", "")
    publish.decide_text("ke", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    kenya = relating(
        "amended_by",
        "rw-law-a",
        place=Place(code="ke", name="Kenya", level="national"),
        identity=Identity(family="legislation", type="law", work_uri="/akn/ke/act/2026/9", title="Act"),
    )
    pair = Pair(tmp_path)
    pair.each(lambda c, s: c.add("ke-doc-b", "ke-law-b", jurisdiction="ke", record=kenya, raw="6" * 64))
    pair.each(lambda c, s: c.add("rw-doc-a", "rw-law-a", words="Amending.", raw="5" * 64))
    pair.run("first")
    pair.run("the link")
    moved = rwanda_law(
        publications=(
            Publication(
                kind="gazette", name="Official Gazette", url="https://www.minijust.gov.rw/new-gazette"
            ),
        )
    )
    pair.each(lambda c, s: c.docs["rw-doc-a"].update(record=moved, approved_at=datetime.now(UTC)))
    pair.run("rw-law-a's link changed")
    pair.run("the link cites it")
    assert pair.run("again") == ("ok",) and pair.last_scope() == {"bounded": True, "works": 0}


def test_f02_a_status_stored_normalised_does_not_plan_its_work_every_run(both_decisions, tmp_path):  # noqa: F811
    """AG-M7S23F-02: a checked status whose link and note a Source stores normalised plans its work once."""
    pair = Pair(tmp_path)
    checked = {"legal_status": "repealed", "as_of": "2026-12-01", "note": "  padded note  ",
               "evidence_url": "https://EXAMPLE.ORG:443/law", "created_at": datetime.now(UTC)}  # fmt: skip
    pair.each(lambda c, s: c.add("rw-doc-1", "rw-law-1", status=checked))
    pair.each(lambda c, s: c.add("rw-doc-2", "rw-law-2", words="Two.", raw="3" * 64))
    pair.run("first")
    pair.run("settled")
    assert pair.run("again") == ("ok",) and pair.last_scope() == {"bounded": True, "works": 0}
