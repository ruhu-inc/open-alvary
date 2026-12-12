"""Phase 0 guards of the multi-country design (docs/architecture/multi-country-ingestion-design.md, 4.2):
a country is named and enabled for each stage, a preparation never writes into a live or already
prepared folder, only one task builds a run's manifest, and a held source is never catalogued or
fetched by default."""

import json

import pytest

from ingestion import registry


class Store:
    """A corpus store in memory whose put keeps an object already there unless asked to replace it, as
    Cloud Storage's ifGenerationMatch=0 does."""

    def __init__(self, objects=None):
        self.objects = dict(objects or {})

    def exists(self, name):
        return name in self.objects

    def get(self, name):
        return self.objects[name]

    def put(self, name, data, content_type, metadata=None, replace=False):
        if name in self.objects and not replace:
            return False
        self.objects[name] = data
        return True

    def list(self, prefix):
        return sorted(n for n in self.objects if n.startswith(prefix))


# --- the registry ---------------------------------------------------------------------------------


def test_only_enabled_countries_and_stages_pass():
    assert registry.require("ng", "prepare") == "ng"
    assert registry.require("rw", "read") == "rw"
    for country, stage, words in (
        (None, "prepare", "no country named"),
        ("", "read", "no country named"),
        ("ke", "prepare", "not an enabled country"),
        ("rw-regulators", "fetch", "fetch is not enabled for rw-regulators"),
        ("rw-regulators", "survey", "survey is not enabled for rw-regulators"),
    ):
        with pytest.raises(registry.NotEnabled, match=words):
            registry.require(country, stage)
    with pytest.raises(ValueError):
        registry.require("ng", "publish")


def test_a_survey_is_its_own_stage():
    # The survey bills nothing: a country may be surveyed before the owner approves a reading budget.
    assert registry.reader_stage("survey") == "survey"
    assert {registry.reader_stage(r) for r in ("ocr", "layout", "check")} == {"read"}
    assert registry.require("gh", "survey") == "gh"
    with pytest.raises(registry.NotEnabled, match="survey is not enabled for rw"):
        registry.require("rw", "survey")
    # Ghana is prepared since 2026-12-06; South Africa, Uganda, OHADA, Tanzania's banking regulators and
    # Rwanda's regulators since 2026-12-12 (ingestion.countries.one_file).
    assert registry.require("gh", "prepare") == "gh"
    assert registry.require("za", "prepare") == "za"


def test_the_registry_check_command_answers_by_exit_status(capsys):
    assert registry.main(["check", "ng", "fetch"]) == 0
    assert registry.main(["check", "ke", "fetch"]) == 2
    assert "not an enabled country" in capsys.readouterr().err
    assert registry.main(["check"]) == 2


# --- the preparation job --------------------------------------------------------------------------


@pytest.fixture
def job(monkeypatch):
    from ingestion import corpus_store, prepare_job

    store = Store()
    monkeypatch.setattr(corpus_store, "open_store", lambda *a, **k: store)
    for name in (
        "PREPARE_COUNTRY",
        "PREPARE_MODE",
        "PREPARE_COLLECTIONS",
        "PREPARE_REBUILD_MANIFEST",
        "PREPARE_SOURCES",
        "PREPARE_LIMIT",
        "CLOUD_RUN_EXECUTION",
        "CLOUD_RUN_TASK_INDEX",
        "CLOUD_RUN_TASK_COUNT",
    ):
        monkeypatch.delenv(name, raising=False)
    return prepare_job, store


@pytest.mark.parametrize("mode", ["prepare", "audit", "details"])
def test_an_unknown_or_unnamed_country_is_refused_in_every_mode(job, monkeypatch, mode):
    """Before 2026-12-05 any country but ng ran Rwanda's preparation, and the details mode defaulted to rw."""
    prepare_job, store = job
    monkeypatch.setenv("PREPARE_MODE", mode)
    with pytest.raises(SystemExit, match="no country named"):
        prepare_job.main()
    monkeypatch.setenv("PREPARE_COUNTRY", "ke")
    with pytest.raises(SystemExit, match="not an enabled country"):
        prepare_job.main()
    assert store.objects == {}  # refused before anything was read or written


def test_a_live_folder_is_refused(job, monkeypatch):
    prepare_job, store = job
    store.objects["state/rw/live.json"] = json.dumps({"country": "rw", "folder": "collections-live"}).encode()
    monkeypatch.setenv("PREPARE_COUNTRY", "ng")  # live for another country is live all the same
    monkeypatch.setenv("PREPARE_COLLECTIONS", "collections-live")
    with pytest.raises(SystemExit, match="collections-live is live for rw"):
        prepare_job.main()
    monkeypatch.setenv("PREPARE_REBUILD_MANIFEST", "1")  # not even its manifest
    with pytest.raises(SystemExit, match="is live for rw"):
        prepare_job.main()


def test_a_folder_already_prepared_is_refused_unless_only_its_manifest_is_rebuilt(job, monkeypatch):
    prepare_job, store = job
    store.objects["collections-a/ng/manifest.json"] = b'{"documents": []}'
    monkeypatch.setenv("PREPARE_COUNTRY", "ng")
    monkeypatch.setenv("PREPARE_COLLECTIONS", "collections-a")
    with pytest.raises(SystemExit, match="already prepared"):
        prepare_job.main()
    rebuilt = []
    from ingestion import nicn

    monkeypatch.setattr(nicn.BucketCollection, "save_manifest", lambda self: rebuilt.append(self.prefix))
    monkeypatch.setenv("PREPARE_REBUILD_MANIFEST", "1")
    monkeypatch.setenv("CLOUD_RUN_TASK_COUNT", "2")
    with pytest.raises(SystemExit, match="one task"):
        prepare_job.main()
    monkeypatch.setenv("CLOUD_RUN_TASK_COUNT", "1")
    assert prepare_job.main() == 0
    assert rebuilt == ["collections-a/ng/"]


def test_a_folder_prepared_for_another_country_is_not_this_ones(job):
    prepare_job, store = job
    store.objects["collections-a/rw/manifest.json"] = b"{}"
    prepare_job.check_destination(store, "ng", "collections-a")  # ng's part of it is not prepared


def test_only_one_of_two_tasks_finishing_together_builds_the_manifest(job, monkeypatch):
    """Two tasks that both find every task's mark both built the manifest (review of draft 2, C1)."""
    prepare_job, store = job
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", "corpus-preparer-x")
    store.objects["work/ng/runs/corpus-preparer-x/task-001-of-002.done"] = b"{}"
    store.objects["work/ng/runs/corpus-preparer-x/task-002-of-002.done"] = b"{}"
    builders = [prepare_job.last_to_finish(store, "ng", task, 2) for task in (0, 1)]
    assert builders == [True, False]
    assert "work/ng/runs/corpus-preparer-x/manifest.lock" in store.objects


# --- the reading and fetching jobs ---------------------------------------------------------------


def test_the_scan_and_fetch_jobs_name_their_country(monkeypatch):
    from ingestion import corpus_store, fetch_job, scan_job

    monkeypatch.setattr(corpus_store, "open_store", lambda *a, **k: pytest.fail("the bucket was opened"))
    monkeypatch.setenv("SCAN_READER", "ocr")
    for name in ("SCAN_COUNTRY", "FETCH_COUNTRY"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(SystemExit, match="no country named"):
        scan_job.main()
    monkeypatch.setenv("SCAN_COUNTRY", "ke")
    with pytest.raises(SystemExit, match="not an enabled country"):
        scan_job.main()
    with pytest.raises(SystemExit, match="no country named"):
        fetch_job.main()
    monkeypatch.setenv("FETCH_COUNTRY", "ke")
    with pytest.raises(SystemExit, match="not an enabled country"):
        fetch_job.main()


def test_rwandas_regulators_are_read_as_every_other_collection_under_rwandas_folders(monkeypatch):
    """Owner, 2026-12-10, "Approve all six": Rwanda's regulators go to cloud_read (work/rw/reading.json),
    never the Gazette's own reader; SCAN_COUNTRY=rw keeps the Gazette's."""
    from ingestion import cloud_read, rwanda, scan_job

    calls = []
    monkeypatch.setattr(
        cloud_read, "run", lambda kind, country, task, tasks, log=print: calls.append((kind, country)) or 0
    )
    monkeypatch.setenv("SCAN_READER", "layout")
    monkeypatch.setenv("SCAN_COUNTRY", "rw-regulators")
    assert scan_job.main() == 0
    assert calls == [("layout", "rw")]
    assert cloud_read.worklist_name("rw") != rwanda.WORKLIST


def test_cloud_read_refuses_a_country_not_enabled(monkeypatch):
    from ingestion import cloud_read, corpus_store

    monkeypatch.setattr(corpus_store, "open_store", lambda *a, **k: pytest.fail("the bucket was opened"))
    with pytest.raises(SystemExit, match="not an enabled country"):
        cloud_read.run("survey", "ke", 0, 1)
    with pytest.raises(SystemExit, match="not an enabled country"):
        cloud_read.main(["summary", "--country", "ke"])


# --- held sources -------------------------------------------------------------------------------


def test_a_held_source_is_never_catalogued_or_fetched_by_default(tmp_path, monkeypatch):
    """Owner, 2026-10-22: the Central Bank was held for its permission (its entry said fetch: True); owner,
    2026-12-08: "Hold lifted". The hold itself still guards any source that carries one."""
    from ingestion import nigeria

    cbn = nigeria.SOURCES["cbn"]
    assert cbn["fetch"] is True and "held" not in cbn
    monkeypatch.setitem(nigeria.SOURCES, "cbn", {**cbn, "held": "a stand-in hold for this test"})
    monkeypatch.setattr(nigeria, "STAGING", tmp_path)
    with pytest.raises(ValueError, match="cbn is held"):
        nigeria.fetch_worklist({"approved_by": "x", "basis": "y"}, ["cbn"])
    with pytest.raises(SystemExit):
        nigeria.main(["catalogue", "cbn"])
    caught = []
    monkeypatch.setattr(
        nigeria, "catalogue", lambda source_id, *args, **kwargs: caught.append(source_id) or {"outcome": "ok"}
    )
    nigeria.main(["catalogue", "all", "--force"])
    assert "cbn" not in caught and caught  # every other source due, the held one left out


def test_ghana_is_prepared_by_its_own_module_never_by_rwandas(job, monkeypatch):
    prepare_job, store = job
    sha = "a" * 64
    item = {
        "source": "parliament-repository",
        "type": "act",
        "sha256": sha,
        "url": "https://example.gh/a.pdf",
        "stored": f"gs://b/sources/gh/parliament-repository/{sha}.pdf",
        "listed": {"title": "Widget Act, 2020", "number": "Act 1038", "year": 2020},
    }
    store.objects["state/gh/sync-ledger.json"] = json.dumps({"items": {"r:1": item}}).encode()
    page = {"page": 1, "nodes": [{"kind": "paragraph", "text": "words", "page": 1}], "text": "words"}
    reading = {"sha256": sha, "version": {}, "pages": [{**page, "tables": [], "furniture": []}]}
    store.objects[f"readings/gh/docai/{sha}.json"] = json.dumps(reading).encode()
    monkeypatch.setenv("PREPARE_COUNTRY", "gh")
    monkeypatch.setenv("PREPARE_COLLECTIONS", "collections-x")
    from ingestion import rwanda

    monkeypatch.setattr(rwanda, "prepare_selection", lambda *a, **k: pytest.fail("Rwanda's preparation ran"))
    assert prepare_job.main() == 0
    manifest = json.loads(store.objects["collections-x/gh/manifest.json"])
    assert [d["id"] for d in manifest["documents"]] == ["gh-act-1038-2020"]


# --- each country's files and state in its own folders ----------------------------------------------


def test_a_work_list_is_fetched_only_for_the_country_it_names(monkeypatch):
    """Before 2026-12-08 the job took the work list's own country for where files go: a list in work/ng/
    naming another country would have stored its files under that country's sources/."""
    from ingestion import corpus_store, fetch_job

    store = Store(
        {"work/ng/fetch.json": json.dumps({"country": "gh", "approval": {"approved_by": "x", "basis": "y"}})}
    )
    monkeypatch.setattr(corpus_store, "open_store", lambda *a, **k: store)
    monkeypatch.setenv("FETCH_COUNTRY", "ng")
    with pytest.raises(SystemExit, match="'gh'"):
        fetch_job.main()


def test_rwanda_s_regulators_never_write_over_rwanda_s_own_state(tmp_path):
    """ingestion.rwanda keeps its ledger at state/rw/sync-ledger.json; the regulators on the shared engine
    (ingestion.countries.rw) keep theirs at state/rw-regulators/, their files under sources/rw/."""
    from dataclasses import replace

    from ingestion import catalogue_engine as engine
    from ingestion.countries import rw

    assert rw.COUNTRY.code == "rw" and rw.COUNTRY.folder == "rw-regulators"
    assert rw.COUNTRY.worklist == "work/rw/fetch.json"  # where the fetch job reads it
    country = replace(rw.COUNTRY, staging=tmp_path)
    (tmp_path / "sync-ledger.json").write_text(json.dumps({"items": {}, "sources": {}}))
    store = Store({"state/rw/sync-ledger.json": b"rwanda's own"})
    engine.push_held(country, store, log=lambda m: None)
    assert store.objects["state/rw/sync-ledger.json"] == b"rwanda's own"
    assert "state/rw-regulators/sync-ledger.json" in store.objects
    assert engine.fetch_worklist(country, {"approved_by": "x", "basis": "y"})["country"] == "rw"
