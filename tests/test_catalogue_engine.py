"""The shared catalogue engine (ingestion.catalogue_engine): a country's source read into its ledger with
the run kept, a held source never read, a stopped listing recorded as stopped, and a fetch work list in
the format the corpus-fetcher job reads."""

import json

import pytest

from ingestion import catalogue_engine as engine
from ingestion import polite, registry

TYPES = ("act", "regulation")


class Client:
    record = False  # no recorder: nothing kept on disk beyond the ledger and catalogue

    def __init__(self):
        self.requests = {"example.org": 1}

    def robots_state(self):
        return {}


def country(tmp_path, reader, **source):
    return engine.Country(
        code="gh",
        staging=tmp_path,
        sources={
            "acts": {
                "name": "Acts",
                "url": "https://example.org/acts",
                "hosts": ["example.org"],
                "file_hosts": ["example.org"],
                "cadence": "weekly",
                "fetch": True,
                **source,
            }
        },
        readers={"acts": reader},
        types=TYPES,
    )


def lists_two(client, found, state, log=print, budget=None):
    found.add(
        "https://example.org/a.pdf", "act", {"title": "Act One, 2020", "year": 2020, "size_bytes": 1000}
    )
    found.add("https://example.org/b.pdf", "regulation", {"title": "Rules, 2021", "year": 2021})
    found.reject("not a law", title="Annual report")


def test_a_source_is_catalogued_into_the_countrys_ledger(tmp_path):
    summary = engine.catalogue(country(tmp_path, lists_two), "acts", client=Client(), log=lambda m: None)
    assert summary["outcome"] == "ok" and summary["items"] == 2 and summary["rejected"] == 1
    ledger = json.loads((tmp_path / "sync-ledger.json").read_text())
    assert sorted(ledger["items"]) == ["acts:https://example.org/a.pdf", "acts:https://example.org/b.pdf"]
    kept = json.loads((tmp_path / "catalogue" / "acts.json").read_text())
    assert kept["rejected"] == [{"reason": "not a law", "title": "Annual report"}]


def test_a_held_source_is_never_read(tmp_path):
    held = country(tmp_path, lists_two, held="owner: waits for permission")
    with pytest.raises(engine.SourceStopped, match="held"):
        engine.catalogue(held, "acts", client=Client())


def test_a_listing_stopped_by_a_refusal_is_recorded_as_stopped_not_empty(tmp_path):
    def refused(client, found, state, log=print, budget=None):
        found.add("https://example.org/a.pdf", "act", {"title": "Act One, 2020"})
        raise polite.Refused("HTTP 403")

    summary = engine.catalogue(country(tmp_path, refused), "acts", client=Client(), log=lambda m: None)
    assert summary["outcome"].startswith("stopped: refused") and summary["complete"] is False


def test_an_unknown_type_is_refused():
    with pytest.raises(ValueError, match="unknown type"):
        engine.Found("acts", TYPES).add("https://example.org/a.pdf", "judgment", {})


def test_the_fetch_work_list_needs_the_owners_approval_and_fetch_enabled(tmp_path, monkeypatch):
    c = country(tmp_path, lists_two)
    engine.catalogue(c, "acts", client=Client(), log=lambda m: None)
    monkeypatch.setitem(registry.COUNTRIES, "gh", frozenset({"catalogue"}))
    with pytest.raises(registry.NotEnabled, match="fetch is not enabled for gh"):
        engine.fetch_worklist(c, {"approved_by": "owner", "basis": "chat 2026-12-05"})
    monkeypatch.setitem(registry.COUNTRIES, "gh", frozenset({"catalogue", "fetch"}))
    with pytest.raises(ValueError, match="needs basis"):
        engine.fetch_worklist(c, {"approved_by": "owner"})
    worklist = engine.fetch_worklist(c, {"approved_by": "owner", "basis": "chat 2026-12-05"})
    assert worklist["country"] == "gh" and worklist["items_total"] == 2
    first = worklist["items"][0]
    assert first["host"] == "example.org" and first["expect"] == "document" and first["stated_bytes"] == 1000
    assert worklist["sources"]["acts"]["file_hosts"] == ["example.org"]


def test_likely_duplicates_are_flagged_by_title_and_year(tmp_path):
    def twice(client, found, state, log=print, budget=None):
        found.add("https://example.org/a.pdf", "act", {"title": "Act One, 2020", "year": 2020})
        found.add("https://example.org/a-copy.pdf", "act", {"title": "ACT ONE 2020", "year": 2020})

    c = country(tmp_path, twice)
    engine.catalogue(c, "acts", client=Client(), log=lambda m: None)
    assert engine.flag_duplicates(c) == {"items_flagged": 2}


def test_a_sources_intermediate_certificate_is_loaded_only_if_it_is_the_pinned_one():
    """Uganda's Parliament sends its certificate without the intermediate (2026-12-06)."""
    import ssl

    import pytest

    from ingestion import polite

    pin = "c06e307f7cfc1d32fa72a4c033c87b90019af216f0775d64978a2eca6c8a230e"
    (pem,) = polite.intermediates([{"file": "geotrust-tls-rsa-ca-g1.pem", "sha256": pin}])
    assert "BEGIN CERTIFICATE" in pem
    with pytest.raises(ValueError, match="not the pinned certificate"):
        polite.intermediates([{"file": "geotrust-tls-rsa-ca-g1.pem", "sha256": "00" * 32}])
    client = polite.PoliteClient({"example.org"}, extra_intermediates=[pem])
    context = client.client._transport._pool._ssl_context
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    assert polite.intermediates(None) == []


def test_items_the_owners_list_review_left_out_never_reach_a_work_list(tmp_path, monkeypatch):
    """Owner, 2026-12-10: only the kept titles of the banking and fintech lists are fetched."""
    review = tmp_path / "gh-left-out.csv"
    review.write_text(
        'url,source,title,left_out_as,reason\nhttps://example.org/b.pdf,acts,"Rules, 2021",drop,not a rule\n'
    )
    c = country(tmp_path, lists_two)
    c.left_out = (review,)
    engine.catalogue(c, "acts", client=Client(), log=lambda m: None)
    monkeypatch.setitem(registry.COUNTRIES, "gh", frozenset({"catalogue", "fetch"}))
    worklist = engine.fetch_worklist(c, {"approved_by": "owner", "basis": "chat 2026-12-10"})
    assert [i["url"] for i in worklist["items"]] == ["https://example.org/a.pdf"]
    assert worklist["left_out"] == {"left out by the owner's list review": 1}
    assert engine.left_out_by_review(c) == {"https://example.org/b.pdf": "drop: not a rule"}
