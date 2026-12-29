"""MAC-01/02 activation A: the website's own data path, public downloads and the legacy API beside them."""

import hashlib
import json
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import site
from api.admission import GLOBAL_KEY, AdmissionMiddleware, pseudonym
from api.catalogue import LegacyCatalogue
from api.public_stats import PublicStats
from api.repositories import LegacyRepository
from api.service import SECURITY_HEADERS, create_service
from exports.release import write_release
from rights.database import PolicyNamespace
from rights.policy import decide
from schema.models import RightsStatus
from tests.test_admission import SECRET, FakeStore, config

SOURCE = "ng-foi-act-2011"


@pytest.fixture
def client(catalogue, store, tmp_path):
    store.save(catalogue)
    write_release(catalogue, tmp_path, "2026-10-05", "ng")
    return TestClient(create_service(store, tmp_path))


def test_every_page_of_the_website_has_its_route(client):
    for route in [
        "/site/v1/project",
        "/site/v1/coverage",
        "/site/v1/stats",
        "/site/v1/sources",
        f"/site/v1/sources/{SOURCE}",
        f"/site/v1/sources/{SOURCE}/text",
        f"/site/v1/rights/{SOURCE}",
        "/site/v1/releases",
        "/site/v1/search?q=freedom",
    ]:
        response = client.get(route)
        assert response.status_code == 200, route
        assert response.headers["cache-control"] == "no-store", route
    assert client.get("/site/v1/search?q=freedom").json()["total"] == 1


def test_the_series_routes_answer_where_no_series_is_published(client):
    # Without the series register (here, no PostgreSQL): an empty list for a place, and no series.
    listed = client.get("/site/v1/series?jurisdiction=ng")
    assert listed.status_code == 200 and listed.json()["items"] == []
    assert listed.headers["cache-control"] == "no-store"
    assert listed.json()["jurisdiction_name"]
    missing = client.get("/site/v1/series/ng-made-up-gazette")
    assert missing.status_code == 404 and missing.json()["code"] == "unavailable"
    assert client.get("/site/v1/series").status_code == 400  # never a list of every series
    assert client.get("/site/v1/series?jurisdiction=ng&page=2").status_code == 400
    assert "publications" not in client.get(f"/site/v1/sources/{SOURCE}").json()


def test_the_home_pages_totals_come_from_the_catalogue_and_are_held_thirty_seconds(catalogue, store):
    store.save(catalogue)
    asked, now = [], [0.0]

    @contextmanager
    def counted():
        asked.append(1)
        with store.engine.begin() as connection:
            yield LegacyCatalogue(LegacyRepository(connection))

    stats = PublicStats(store.engine, counted, None, PolicyNamespace(), clock=lambda: now[0])
    first = stats.current()
    assert first["usage"] is None  # no usage totals in SQLite
    shown = first["catalogue"]
    assert (
        shown["official_sources"] == 5
        and shown["verified_texts"] == 0
        and shown["rights_basis_share"] is None
    )
    assert shown["jurisdictions"] == [{"id": "ng", "name": "Nigeria", "count": 5}]
    assert shown["kinds"] == [{"value": "act", "count": 4}, {"value": "constitution", "count": 1}]
    now[0] = 29.9
    assert stats.current() is first and len(asked) == 1
    now[0] = 30.0
    assert stats.current() is not first and len(asked) == 2


def test_fixed_pages_of_twenty_up_to_page_25(client):
    first = client.get("/site/v1/sources").json()
    assert first["page"] == 1 and first["page_size"] == 20 and first["last_page"] == 1
    assert client.get("/site/v1/sources?page=25").status_code == 200
    beyond = client.get("/site/v1/sources?page=26")
    assert beyond.status_code == 400 and beyond.json()["code"] == "beyond_bounds"
    assert "refine" in beyond.json()["detail"]
    assert client.get("/site/v1/search?q=freedom&page=26").json()["code"] == "beyond_bounds"
    for bad in ["page=0", "page=-1", "page=two", "limit=100", "offset=20", "cursor=x", "access=secret"]:
        response = client.get("/site/v1/sources?" + bad)
        assert response.status_code == 400 and response.json()["code"] == "invalid_input", bad


def test_search_needs_a_bounded_query(client):
    assert client.get("/site/v1/search").json()["code"] == "invalid_input"
    assert client.get("/site/v1/search?q=" + "x" * 201).json()["code"] == "invalid_input"
    assert client.get("/site/v1/search?q=%20%20").status_code == 400


def test_credentials_are_refused_and_never_served(client):
    for header in ["Bearer oa_live_x", "Basic dXNlcjpwYXNz", "anything"]:
        response = client.get("/site/v1/sources", headers={"Authorization": header})
        assert response.status_code == 400
        assert response.headers["content-type"] == "application/problem+json"
        body = response.json()
        assert body["code"] == "credential_not_accepted" and body["request_id"]
        assert response.headers["cache-control"] == "no-store"


def test_no_cors_and_no_writes(client):
    response = client.get("/site/v1/sources", headers={"Origin": "https://elsewhere.example"})
    assert "access-control-allow-origin" not in response.headers
    preflight = client.options(
        "/site/v1/sources",
        headers={"Origin": "https://elsewhere.example", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in preflight.headers
    assert client.post("/site/v1/sources", json={}).status_code == 405


def test_missing_source_is_a_problem_not_a_page(client):
    response = client.get("/site/v1/sources/missing")
    assert response.status_code == 404 and response.json()["code"] == "unavailable"
    assert response.headers["content-type"] == "application/problem+json"


def test_releases_download_from_the_website_with_checksums(client):
    releases = client.get("/site/v1/releases").json()
    assert releases
    for release in releases:
        assert release["download_base"].startswith("/downloads/")
        for filename, info in release["files"].items():
            response = client.get(release["download_base"] + "/" + filename)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store"
            assert hashlib.sha256(response.content).hexdigest() == info["sha256"]


def test_old_download_links_redirect_permanently(client):
    base = client.get("/api/releases").json()[0]["download_base"]  # the legacy listing: /releases/...
    response = client.get(f"/api{base}/manifest.json", follow_redirects=False)
    assert response.status_code == 308
    assert response.headers["location"] == base.replace("/releases", "/downloads", 1) + "/manifest.json"
    assert client.get(f"/api{base}/manifest.json").status_code == 200


def test_downloads_recheck_and_refuse_withdrawn_or_unknown_files(cleared, store, tmp_path):
    store.save(cleared)
    write_release(cleared, tmp_path, "2026-10-05", "ng", metadata_only=True)
    client = TestClient(create_service(store, tmp_path))
    url = "/downloads/2026-10-05/ng/metadata/sources.jsonl"
    assert client.get(url).status_code == 200
    assert client.get("/downloads/2026-10-05/ng/metadata/ng.json").json()["code"] == "unavailable"
    cleared.rights[0].status = "RIGHTS_UNDER_REVIEW"
    store.save(cleared)
    withdrawn = client.get(url)
    assert withdrawn.status_code == 410 and withdrawn.json()["code"] == "withdrawn"
    assert client.get("/site/v1/releases").json() == []


def test_a_release_holding_full_text_is_never_listed_or_served(cleared, store, tmp_path):
    store.save(cleared)
    write_release(cleared, tmp_path, "2026-10-05", "ng")  # corpus mode: holds the cleared text
    write_release(cleared, tmp_path, "2026-10-05", "ng", metadata_only=True)
    client = TestClient(create_service(store, tmp_path))
    assert [manifest["mode"] for manifest in client.get("/site/v1/releases").json()] == ["metadata"]
    for name in ("versions.jsonl", "manifest.json"):
        refused = client.get(f"/downloads/2026-10-05/ng/corpus/{name}")
        assert refused.status_code == 404 and refused.json()["code"] == "unavailable"
    assert client.get("/downloads/2026-10-05/ng/metadata/manifest.json").status_code == 200


def test_withdrawal_takes_effect_on_the_next_request(cleared, store, tmp_path):
    store.save(cleared)
    client = TestClient(create_service(store, tmp_path))
    source = cleared.sources[0].id
    reading = client.get(f"/site/v1/sources/{source}/text").json()
    assert reading["text"] and reading["canonical_text"] and reading["texts"]
    cleared.rights[0].status = "RIGHTS_UNDER_REVIEW"
    store.save(cleared)
    reading = client.get(f"/site/v1/sources/{source}/text").json()
    assert reading["text"] is None and reading["texts"] == [] and "canonical_text" not in reading
    # The route that sent every language of a record at once is gone: no page asks for it.
    assert client.get(f"/site/v1/sources/{source}/versions").status_code == 404


def test_legacy_api_unchanged_beside_the_site(client):
    assert client.get("/api/sources").json()["total"] == client.get("/site/v1/sources").json()["total"]
    assert client.get("/api/sources?limit=2&offset=2").status_code == 200
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/api/healthz").json() == {"status": "ok"}


def test_security_txt_follows_rfc_9116_and_is_renewed_before_it_lapses(client, monkeypatch):
    monkeypatch.setenv("PUBLIC_DOMAIN", "open.alvary.ai")
    response = client.get("/.well-known/security.txt")
    assert response.status_code == 200 and response.headers["content-type"] == "text/plain; charset=utf-8"
    fields = [line.split(": ", 1) for line in response.text.splitlines()]
    assert fields == [
        ["Contact", "mailto:hello@ruhu.ai"],
        ["Expires", fields[1][1]],
        ["Policy", "https://open.alvary.ai/security#disclosure"],
        ["Canonical", "https://open.alvary.ai/.well-known/security.txt"],  # the API's domain is not live yet
        ["Preferred-Languages", "en"],
    ]
    expires = datetime.strptime(fields[1][1], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    # RFC 9116 asks for less than a year ahead; renew api/security_txt.EXPIRES before this fails.
    assert timedelta(days=30) < expires - datetime.now(UTC) < timedelta(days=366)
    assert "/security" in client.get("/sitemap.xml").text


def test_service_refuses_to_start_without_the_site_class(monkeypatch, tmp_path, store):
    path = tmp_path / "admission.json"
    values = {
        k: (v.hex() if isinstance(v, bytes) else v) for k, v in config().__dict__.items() if v is not None
    }
    path.write_text(json.dumps(values))
    monkeypatch.setenv("ALVARY_ADMISSION_CONFIG", str(path))
    monkeypatch.delenv("ALVARY_SITE_ADMISSION_CONFIG", raising=False)
    with pytest.raises(ValueError, match="ALVARY_SITE_ADMISSION_CONFIG"):
        create_service(store, tmp_path)


def named_in_sitemap(client) -> set[str]:
    answer = client.get("/sitemap.xml")
    assert answer.status_code == 200
    return set(re.findall(r"/sources/([^<]+)</loc>", answer.text))


@pytest.fixture
def no_rest(monkeypatch):
    monkeypatch.setattr(site, "SITEMAP_REST_PER_WALK_SECOND", 0)


def test_the_sitemap_names_exactly_the_records_the_policy_makes_public(catalogue, store, tmp_path, no_rest):
    store.save(catalogue)
    client = TestClient(create_service(store, tmp_path))
    answer = client.get("/sitemap.xml")
    assert answer.status_code == 200 and answer.headers["content-type"].startswith("application/xml")
    assert answer.headers["cache-control"] == "no-store"  # it names records (F01)
    assert "/about</loc>" in answer.text
    assert named_in_sitemap(client) == {r.source_id for r in catalogue.rights if decide(r).metadata}


@pytest.mark.parametrize("change", [{"metadata_public": False}, {"status": RightsStatus.RESTRICTED}])
def test_a_record_withdrawn_from_view_is_gone_from_the_next_sitemap(
    catalogue, store, tmp_path, change, no_rest
):
    store.save(catalogue)
    client = TestClient(create_service(store, tmp_path))
    assert SOURCE in named_in_sitemap(client)
    catalogue.rights = [r.model_copy(update=change) if r.source_id == SOURCE else r for r in catalogue.rights]
    store.save(catalogue)
    assert SOURCE not in named_in_sitemap(client)
    assert not decide(next(r for r in catalogue.rights if r.source_id == SOURCE)).metadata


def test_the_sitemap_reads_no_records_body(catalogue, store, tmp_path, monkeypatch):
    store.save(catalogue)
    client = TestClient(create_service(store, tmp_path))

    def never(row):
        raise AssertionError("the sitemap needs only the IDs")

    monkeypatch.setattr(LegacyRepository, "_pair", staticmethod(never))
    assert SOURCE in named_in_sitemap(client)


def test_an_instance_walks_the_records_for_the_sitemap_once_at_a_time(
    catalogue, store, tmp_path, monkeypatch, no_rest
):
    store.save(catalogue)
    client = TestClient(create_service(store, tmp_path))
    started, finish = threading.Event(), threading.Event()
    walk = LegacyRepository.public_source_ids

    def slow(self, limit):
        started.set()
        assert finish.wait(10)
        return walk(self, limit)

    monkeypatch.setattr(LegacyRepository, "public_source_ids", slow)
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(client.get, "/sitemap.xml")
        assert started.wait(10)
        second = client.get("/sitemap.xml")  # answered at once, holding no thread
        finish.set()
        assert first.result().status_code == 200
    assert second.status_code == 503 and second.json()["code"] == "temporarily_unavailable"
    assert second.headers["retry-after"] == "5"
    assert client.get("/sitemap.xml").status_code == 200  # and the next walk goes ahead


@pytest.fixture
def measured_walk(monkeypatch):
    # Only the sitemap guard sees this clock. Database or scheduler delays
    # otherwise get multiplied by 49 along with a sleep in the test.
    now = 100.0
    monkeypatch.setattr(site, "time", SimpleNamespace(monotonic=lambda: now))
    walk = LegacyRepository.public_source_ids

    def takes_a_while(self, *args, **kwargs):
        nonlocal now
        now += 0.05
        return walk(self, *args, **kwargs)

    monkeypatch.setattr(LegacyRepository, "public_source_ids", takes_a_while)


def test_a_longer_walk_earns_a_longer_rest_and_nothing_is_kept_meanwhile(
    catalogue, store, tmp_path, measured_walk
):
    store.save(catalogue)
    client = TestClient(create_service(store, tmp_path))
    assert client.get("/sitemap.xml").status_code == 200
    rested = client.get("/sitemap.xml")  # 0.05 seconds' walk: about 2.5 seconds' rest
    assert rested.status_code == 503 and rested.headers["retry-after"] == "3"
    assert "/sources/" not in rested.text
    assert client.get("/site/v1/sources").status_code == 200  # the website goes on regardless


SITEMAP = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


def listed_in(answer) -> tuple[str, list[str]]:
    """What a sitemap answer is, and the addresses it gives; and that it is well formed, for search engines."""
    assert answer.status_code == 200 and answer.headers["content-type"].startswith("application/xml")
    assert answer.headers["cache-control"] == "no-store"  # it names records (F01)
    root = ElementTree.fromstring(answer.text)
    return root.tag.removeprefix(SITEMAP), [loc.text for loc in root.iter(f"{SITEMAP}loc")]


def through_the_index(client) -> list[list[str]]:
    kind, files = listed_in(client.get("/sitemap.xml"))
    assert kind == "sitemapindex"
    paths = [urlsplit(address).path for address in files]
    # At the root: a sitemap may only list addresses below its own directory.
    assert paths == [f"/sitemap-{n}.xml" for n in range(1, len(files) + 1)]
    found = [listed_in(client.get(path)) for path in paths]
    assert {kind for kind, _ in found} == {"urlset"}
    return [addresses for _, addresses in found]


@pytest.mark.parametrize("over", [1, 2, 3, 4, 40])
def test_past_what_one_file_may_list_the_sitemap_is_an_index_of_numbered_files(
    catalogue, store, tmp_path, monkeypatch, no_rest, over
):
    store.save(catalogue)
    client = TestClient(create_service(store, tmp_path))
    kind, everything = listed_in(client.get("/sitemap.xml"))
    assert kind == "urlset"
    limit = max(len(everything) - over, 1)
    monkeypatch.setattr(site, "MAX_SITEMAP_URLS", limit)
    files = through_the_index(client)
    assert [address for addresses in files for address in addresses] == everything  # each once, in order
    assert all(len(addresses) == limit for addresses in files[:-1]) and 1 <= len(files[-1]) <= limit
    assert len(files) == math.ceil(len(everything) / limit)


def test_a_catalogue_just_filling_one_file_keeps_the_one_file(
    catalogue, store, tmp_path, monkeypatch, no_rest
):
    store.save(catalogue)
    client = TestClient(create_service(store, tmp_path))
    _, everything = listed_in(client.get("/sitemap.xml"))
    monkeypatch.setattr(site, "MAX_SITEMAP_URLS", len(everything))
    assert listed_in(client.get("/sitemap.xml")) == ("urlset", everything)
    assert listed_in(client.get("/sitemap-1.xml")) == ("urlset", everything)
    assert client.get("/sitemap-2.xml").status_code == 404


def test_a_record_withdrawn_from_view_is_gone_from_its_numbered_file_at_once(
    catalogue, store, tmp_path, monkeypatch, no_rest
):
    store.save(catalogue)
    client = TestClient(create_service(store, tmp_path))
    _, everything = listed_in(client.get("/sitemap.xml"))
    monkeypatch.setattr(site, "MAX_SITEMAP_URLS", len(everything) - 2)
    assert [address for addresses in through_the_index(client) for address in addresses] == everything
    assert any(address.endswith(f"/sources/{SOURCE}") for address in everything)
    catalogue.rights = [
        r.model_copy(update={"metadata_public": False}) if r.source_id == SOURCE else r
        for r in catalogue.rights
    ]
    store.save(catalogue)
    left = [address for addresses in through_the_index(client) for address in addresses]
    assert left == [address for address in everything if not address.endswith(f"/sources/{SOURCE}")]


@pytest.mark.parametrize(
    "number", ["0", "01", "-1", "x", "1x", "1.5", "50001", "99999", "100000", "9" * 5000]
)
def test_a_number_no_index_would_name_costs_no_walk(catalogue, store, tmp_path, monkeypatch, number):
    store.save(catalogue)
    client = TestClient(create_service(store, tmp_path))

    def never(*_args, **_kwargs):
        raise AssertionError("no walk for this")

    monkeypatch.setattr(LegacyRepository, "public_source_ids", never)
    answer = client.get(f"/sitemap-{number}.xml")
    assert answer.status_code == 404 and answer.json()["code"] == "unavailable"
    assert answer.headers["cache-control"] == "no-store"


def test_a_file_past_the_last_is_not_found(catalogue, store, tmp_path, no_rest):
    store.save(catalogue)
    client = TestClient(create_service(store, tmp_path))
    answer = client.get("/sitemap-2.xml")
    assert answer.status_code == 404 and answer.json()["code"] == "unavailable"


@pytest.mark.parametrize(
    ("first", "then"), [("/sitemap.xml", "/sitemap-1.xml"), ("/sitemap-1.xml", "/sitemap.xml")]
)
def test_the_index_and_the_files_share_one_walk_at_a_time_and_its_rest(
    catalogue, store, tmp_path, measured_walk, first, then
):
    store.save(catalogue)
    client = TestClient(create_service(store, tmp_path))
    assert client.get(first).status_code == 200
    rested = client.get(then)
    assert rested.status_code == 503 and rested.json()["code"] == "temporarily_unavailable"
    assert rested.headers["retry-after"] == "3"
    assert "/sources/" not in rested.text


def test_a_full_file_of_the_longest_addresses_stays_under_the_size_limit():
    # The longest ID there may be, with each character after the first escaped, on the longest host name.
    longest = "a" + ":" * 159
    assert re.fullmatch(r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,159}$", longest)
    base = "https://" + "h" * 253
    body = site._sitemap(base, (), [longest] * site.MAX_SITEMAP_URLS).body
    assert body.count(b"<url>") == 50_000
    assert len(body) < 50 * 1024 * 1024  # sitemaps.org: 52,428,800 bytes, uncompressed
    assert len(f"{base}/sources/{quote(longest)}") < 2048  # and each address under 2,048 characters


def site_app(store):
    app = FastAPI()
    app.add_middleware(AdmissionMiddleware, config=config(), store=store, route_class="site")

    @app.get("/sources")
    def sources():
        return {"items": []}

    return TestClient(app)


HEADERS = {"X-Forwarded-For": "203.0.113.7"}


def test_site_class_keeps_its_own_buckets_and_ceiling():
    key = "site:" + pseudonym(SECRET, "203.0.113.7").replace(":", "-")
    store = FakeStore([{"admitted": True, "lease_id": "l", "buckets": {key: {"remaining": 9, "reset": 2}}}])
    response = site_app(store).get("/sources", headers=HEADERS)
    assert response.status_code == 200
    request = store.requests[0]
    assert [b["key"] for b in request["buckets"]] == [key]
    assert {c["key"] for c in request["concurrency"]} == {key, "site:global-all"}
    # The database accepts keys of one shape: name, one colon, then letters, digits, - and _.
    shape = re.compile(r"^[a-z]+:[A-Za-z0-9_-]{1,128}$")
    assert all(shape.match(k) for k in [key, "site:global-all", GLOBAL_KEY])
    assert response.headers["open-alvary-quota-tier"] == "site"
    assert response.headers["ratelimit-policy"].startswith('"site"')


def test_site_class_refusals_are_problem_details():
    key = "site:" + pseudonym(SECRET, "203.0.113.7").replace(":", "-")
    # A wait is never longer than the bucket's time to earn one token (2 s at 30 a minute).
    store = FakeStore([{"admitted": False, "blocked": [key], "retry_after": 2}])
    response = site_app(store).get("/sources", headers=HEADERS)
    assert response.status_code == 429 and response.headers["retry-after"] == "2"
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["code"] == "rate_limited" and response.json()["retry_after_seconds"] == 2
    down = site_app(FakeStore(["down"])).get("/sources", headers=HEADERS)
    assert down.status_code == 503 and down.json()["code"] == "temporarily_unavailable"


def test_every_response_carries_the_websites_security_headers(client):
    for path in ["/site/v1/sources", "/api/sources", "/healthz", "/site/v1/sources?page=99"]:
        headers = client.get(path).headers
        assert "default-src 'self'" in headers["content-security-policy"], path
        assert headers["strict-transport-security"].startswith("max-age="), path
        assert headers["referrer-policy"] == "strict-origin-when-cross-origin", path
        assert headers["x-content-type-options"] == "nosniff", path


def test_no_answer_lets_a_page_address_such_as_a_search_reach_another_site(catalogue, store, tmp_path):
    """Referrer-Policy on every answer the public service sends: the website's pages (a search page's
    address holds its ?q=), refusals and failures included (owner, 2026-10-21)."""
    store.save(catalogue)
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "index.html").write_text("<h1>Open Alvary</h1>")
    app = create_service(store, tmp_path, frontend=tmp_path / "web")

    @app.get("/failing")
    def failing():
        raise RuntimeError("private-error-content")

    app.router.routes.insert(0, app.router.routes.pop())  # ahead of the website's catch-all
    client = TestClient(app, raise_server_exceptions=False)
    paths = {
        "/": 200,
        "/browse?q=data+protection": 200,
        f"/sources/{SOURCE}": 200,
        "/missing.js": 404,
        "/site/v1/search?q=data+protection": 200,
        "/site/v1/missing": 404,
        "/robots.txt": 200,
        "/failing": 500,
    }
    answers = {path: client.get(path) for path in paths} | {"POST /": client.post("/")}
    assert {path: answer.status_code for path, answer in answers.items()} == paths | {"POST /": 405}
    policies = {path: answer.headers.get("referrer-policy") for path, answer in answers.items()}
    assert policies == {path: "strict-origin-when-cross-origin" for path in answers}
    failed = answers["/failing"]
    assert {name: failed.headers.get(name) for name in SECURITY_HEADERS} == SECURITY_HEADERS
    assert "private-error-content" not in failed.text


def test_an_address_that_is_no_page_is_not_found_and_the_api_host_sends_pages_to_the_site(
    catalogue, store, tmp_path, monkeypatch
):
    """Findings 2026-11-16, item 20: an unknown address answered 200, the whole site was served on the
    API's host too, and the sitemap left out the terms pages."""
    store.save(catalogue)
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "index.html").write_text("<h1>Open Alvary</h1>")
    monkeypatch.setenv("PUBLIC_DOMAIN", "open.example.org")
    monkeypatch.setenv("ALVARY_API_ORIGIN", "https://api.example.org")
    client = TestClient(create_service(store, tmp_path, frontend=tmp_path / "web"))
    pages = ["/", "/browse", "/browse/", f"/sources/{SOURCE}", "/terms", "/acceptable-use", "/docs/anything"]
    for path in pages:
        assert client.get(path).status_code == 200, path
    for path in ["/no-such-page", "/search", f"/sources/{SOURCE}/more", "/browse/x", "/.git/config"]:
        missing = client.get(path)
        assert missing.status_code == 404 and missing.text == "<h1>Open Alvary</h1>", path  # it says so
    moved = client.get("/browse?q=land", headers={"host": "api.example.org"}, follow_redirects=False)
    assert moved.status_code == 308 and moved.headers["location"] == "https://open.example.org/browse?q=land"
    assert (
        client.get("/", headers={"host": "api.example.org:443"}, follow_redirects=False).headers["location"]
        == "https://open.example.org/"
    )
    assert (
        client.get("/site/v1/sources", headers={"host": "api.example.org"}).status_code == 200
    )  # not a page
    listed = client.get("/sitemap.xml").text
    assert (
        "https://open.example.org/terms<" in listed and "https://open.example.org/acceptable-use<" in listed
    )


def test_the_built_website_is_served_beside_the_data(catalogue, store, tmp_path):
    store.save(catalogue)
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "index.html").write_text("<h1>Open Alvary</h1>")
    client = TestClient(create_service(store, tmp_path, frontend=tmp_path / "web"))
    assert client.get("/").text == "<h1>Open Alvary</h1>"
    assert client.get("/site/v1/sources").status_code == 200


def test_filters_counts_and_sorting(client):
    listing = client.get("/site/v1/sources").json()
    facets = {name: {f["value"]: f for f in values} for name, values in listing["facets"].items()}
    assert facets["jurisdiction"]["ng"]["label"] == "Nigeria" and facets["jurisdiction"]["ng"]["count"] == 5
    assert facets["language"]["en"]["label"] == "English"
    assert facets["type"]["act"]["count"] == 4 and facets["type"]["constitution"]["count"] == 1
    acts = client.get("/site/v1/sources?type=act").json()
    assert acts["total"] == 4 and all(s["document_type"] == "act" for s in acts["items"])
    # A selected filter still shows its alternatives with their counts.
    assert {f["value"] for f in acts["facets"]["type"]} == {"act", "constitution"}
    newest = [s["year"] for s in client.get("/site/v1/sources?sort=newest").json()["items"]]
    assert newest == sorted(newest, reverse=True)
    assert client.get("/site/v1/sources?year=2011").json()["total"] == 1
    assert client.get("/site/v1/search?q=freedom&type=constitution").json()["total"] == 0
    for bad in ["sort=random", "type=a%20b", "year=" + "9" * 70]:
        assert client.get("/site/v1/sources?" + bad).json()["code"] == "invalid_input", bad


def test_search_ranks_titles_first_and_reads_summaries(client):
    found = client.get("/site/v1/search?q=information").json()
    assert found["items"][0]["id"] == SOURCE and found["sort"] == "relevance"
    assert client.get("/site/v1/search?q=fundamental%20rights").json()["total"] == 1  # in a summary


def test_source_record_carries_plain_names(client):
    record = client.get(f"/site/v1/sources/{SOURCE}").json()
    assert record["jurisdiction_name"] == "Nigeria" and record["language_name"] == "English"
    assert record["authority_name"] and record["summary"] and record["year"] == 2011


def test_a_records_history_lists_checked_links_both_ways_and_the_law_in_force_now(catalogue, store, tmp_path):
    from schema.models import Amendment

    later = next(s for s in catalogue.sources if s.id == "ng-isa-2025")
    newest = later.model_copy(
        update={"id": "ng-isa-2030", "title": "Investments and Securities Act 2030", "year": 2030}
    )
    rights = next(r for r in catalogue.rights if r.source_id == later.id)
    catalogue.sources.append(newest)
    catalogue.rights.append(rights.model_copy(update={"id": "rights-ng-isa-2030", "source_id": newest.id}))
    evidence = "https://www.sec.gov.ng/documents/1319/Investments_and_Securities_Act_2025_x9rSXtI.pdf"

    def link(source, kind, target, verified=True):
        return Amendment(id=f"{source}-{kind}-{target}", source_id=source, target_source_id=target, kind=kind,
                         evidence_url=evidence, verified=verified)  # fmt: skip

    catalogue.amendments = [
        link("ng-isa-2025", "repeals", "ng-isa-2007"),
        link("ng-isa-2030", "repeals", "ng-isa-2025"),
        link("ng-cbn-act-2007", "made_under", "ng-constitution-1999"),
        link("ng-foi-act-2011", "amends", "ng-isa-2007", verified=False),  # not checked: not shown
    ]
    store.save(catalogue)
    client = TestClient(create_service(store, tmp_path))
    first = client.get("/site/v1/sources/ng-isa-2007/relationships").json()
    assert first["legal_status"] == "repealed"
    assert first["current"] == {
        "source_id": "ng-isa-2030",
        "title": newest.title,
        "citation": newest.citation,
    }
    assert [(r["kind"], r["source_id"], r["verified"]) for r in first["items"]] == [
        ("repealed_by", "ng-isa-2025", True)
    ]
    middle = client.get("/site/v1/sources/ng-isa-2025/relationships").json()
    assert {(r["kind"], r["source_id"]) for r in middle["items"]} == {
        ("repeals", "ng-isa-2007"),
        ("repealed_by", "ng-isa-2030"),
    }
    assert middle["current"]["source_id"] == "ng-isa-2030"
    constitution = client.get("/site/v1/sources/ng-constitution-1999/relationships").json()
    assert (
        constitution["items"] == []
        and constitution["enables_total"] == 1
        and constitution["next_cursor"] is None  # since M9d-1 each list says where it continues
    )
    assert constitution["enables"][0]["kind"] == "enables" and constitution["current"] is None
    # A record withdrawn from public view drops out of the others' history.
    store.save(catalogue.model_copy(update={"rights": [
        r.model_copy(update={"metadata_public": False}) if r.source_id == "ng-isa-2030" else r for r in catalogue.rights
    ]}))  # fmt: skip
    assert (
        client.get("/site/v1/sources/ng-isa-2007/relationships").json()["current"]["source_id"]
        == "ng-isa-2025"
    )
    assert client.get("/site/v1/sources/ng-isa-2030/relationships").json()["code"] == "unavailable"


def test_a_laws_many_instruments_come_a_page_at_a_time_and_agents_get_the_same(catalogue, store, tmp_path):
    from api.catalogue import InvalidSearch, LegacyCatalogue
    from api.main import create_app
    from api.repositories import LegacyRepository
    from schema.models import Amendment

    law = next(s for s in catalogue.sources if s.id == "ng-isa-2025")
    rights = next(r for r in catalogue.rights if r.source_id == law.id)
    for n in range(30):
        order = law.model_copy(update={"id": f"ng-order-{n:02d}", "title": f"Order {n}", "year": 2026})
        catalogue.sources.append(order)
        catalogue.rights.append(rights.model_copy(update={"id": f"rights-{order.id}", "source_id": order.id}))
        catalogue.amendments.append(
            Amendment(
                id=f"made-{n:02d}",
                source_id=order.id,
                target_source_id=law.id,
                kind="made_under",
                evidence_url="https://example.org/order",
                verified=True,
            )  # fmt: skip
        )
    catalogue.amendments = [a.model_copy(update={"verified": True}) for a in catalogue.amendments]
    store.save(catalogue)
    with store.engine.connect() as connection:
        service = LegacyCatalogue(LegacyRepository(connection))
        first = service.relationships(law.id)
        assert first.total == 31 and len(first.items) == 25  # its repeal first, then the orders
        assert [i.kind for i in first.items[:2]] == ["repeals", "enables"] and first.next_cursor
        second = service.relationships(law.id, cursor=first.next_cursor)
        assert [i.source_id for i in second.items] == [f"ng-order-{n:02d}" for n in range(24, 30)]
        assert second.next_cursor is None
        orders = service.relationships(law.id, kinds=["enables"], limit=100)
        assert orders.total == 30 and {i.kind for i in orders.items} == {"enables"}
        for bad in ({"cursor": "not-a-cursor"}, {"limit": 101}, {"kinds": ["parent_of"]}):
            with pytest.raises(InvalidSearch):
                service.relationships(law.id, **bad)
    agent = TestClient(create_app(store, tmp_path))
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call"}
    listed = agent.post("/mcp", json={"jsonrpc": "2.0", "id": 0, "method": "tools/list"}).json()
    assert "get_relationships" in {t["name"] for t in listed["result"]["tools"]}
    answer = agent.post(
        "/mcp",
        json=call | {"params": {"name": "get_relationships", "arguments": {"source_id": "ng-isa-2007"}}},
    ).json()["result"]
    history = json.loads(answer["content"][0]["text"])
    assert history["current"]["source_id"] == "ng-isa-2025" and history["items"][0]["kind"] == "repealed_by"
    refused = agent.post(
        "/mcp",
        json=call | {"params": {"name": "get_relationships", "arguments": {"source_id": law.id, "limit": 0}}},
    ).json()
    assert refused["error"]["code"] == -32602


def test_the_reviewed_vocabulary_is_served_from_both_ends_in_the_readers_order(catalogue, store, tmp_path):
    from api.catalogue import LegacyCatalogue
    from api.repositories import LegacyRepository
    from schema.models import Amendment

    kinds = ("commences", "transposes", "domesticates", "implements", "ratifies", "cites")
    catalogue.amendments += [
        Amendment(id=f"link-{kind}", source_id="ng-foi-act-2011", target_source_id="ng-cbn-act-2007", kind=kind,
                  evidence_url="https://example.org/synthetic-link", verified=True)
        for kind in kinds
    ]  # fmt: skip
    store.save(catalogue)
    with store.engine.connect() as connection:
        service = LegacyCatalogue(LegacyRepository(connection))
        forward = [i.kind for i in service.relationships("ng-foi-act-2011").items]
        backward = [i.kind for i in service.relationships("ng-cbn-act-2007").items]
        assert forward == ["transposes", "domesticates", "implements", "ratifies", "commences", "cites"]
        assert backward == ["commenced_by", "transposed_by", "domesticated_by", "implemented_by",
                            "ratified_by", "cited_by"]  # fmt: skip
        assert [i.source_id for i in service.relationships("ng-cbn-act-2007", kinds=["cited_by"]).items] == [
            "ng-foi-act-2011"
        ]
    site = TestClient(create_service(store, tmp_path)).get("/site/v1/sources/ng-cbn-act-2007/relationships")
    assert [i["kind"] for i in site.json()["items"]] == backward


def test_behind_front_door_only_its_requests_are_served(catalogue, store, tmp_path, monkeypatch):
    store.save(catalogue)
    monkeypatch.setenv("ALVARY_FRONT_DOOR_ID", "fd-1")
    client = TestClient(create_service(store, tmp_path))
    refused = client.get("/site/v1/project")
    assert refused.status_code == 403 and refused.json()["code"] == "wrong_address"
    assert refused.headers["x-content-type-options"] == "nosniff"  # still with the security headers
    assert client.get("/site/v1/project", headers={"X-Azure-FDID": "fd-2"}).status_code == 403
    assert client.get("/site/v1/project", headers={"X-Azure-FDID": "fd-1"}).status_code == 200
    assert client.get("/healthz").status_code == 200  # the platform's probes come straight in
    assert client.get("/livez").status_code == 200


def test_liveness_needs_no_database_and_health_still_reads_it(catalogue, store, tmp_path, monkeypatch):
    """A platform restarts an instance whose liveness probe fails: /livez answers while the database cannot,
    and /healthz, which startup, readiness, the uptime check and the site-down alert read, says it cannot."""
    from sqlalchemy.exc import OperationalError

    store.save(catalogue)
    client = TestClient(create_service(store, tmp_path))
    assert client.get("/livez").json() == {"status": "ok"} and client.get("/healthz").status_code == 200

    def unreachable(*args, **kwargs):
        raise OperationalError("SELECT 1", {}, ConnectionError("no connection to spare"))

    monkeypatch.setattr(store.engine, "connect", unreachable)
    live = client.get("/livez")
    assert live.status_code == 200 and live.headers["cache-control"] == "no-store"
    assert client.get("/healthz").status_code == 503


# Values a caller can send by mistake or on purpose: a digit that is not 0-9, a negative, a number no
# database integer holds, a stray %, and a very long word.
ODD = ("²", "-1", "9" * 40, "%", "a" * 4000)
# Parameters the website's data path reads for itself rather than declaring.
READ_BY_HAND = ("page", "offset", "limit", "cursor", "q", "jurisdiction", "access", "type", "language")


def _get_routes(routes, prefix=""):
    from fastapi.routing import APIRoute
    from starlette.routing import Mount

    for route in routes:
        if isinstance(route, Mount):
            yield from _get_routes(route.app.routes, prefix + route.path)
        elif isinstance(route, APIRoute) and "GET" in route.methods:
            yield prefix + route.path, [q.name for q in route.dependant.query_params]


def test_odd_values_in_any_parameter_or_path_never_answer_a_server_error(client):
    """Consolidated findings item 11: every input is refused or answered, never a 500 or a long hold.
    Measured by the work done, not by the clock: other programs may be using the machine."""
    routes = list(_get_routes(client.app.routes))
    assert any(path.startswith("/site/v1/") for path, _ in routes)
    failures = []
    for path, declared in routes:
        names = [*declared, *(READ_BY_HAND if path.startswith("/site/") else ())]
        holes = re.findall(r"\{[^}]+\}", path)
        for value in ODD:
            shaped = path
            for hole in holes:
                shaped = shaped.replace(hole, quote(value, safe="") if ":path" not in hole else quote(value))
            if holes:
                started = time.process_time()
                answer = client.get(shaped)
                if answer.status_code >= 500 or time.process_time() - started > 1:
                    failures.append((shaped[:80], answer.status_code))
            for name in names:
                answer = client.get(re.sub(r"\{[^}]+\}", SOURCE, path), params={name: value})
                if answer.status_code >= 500:
                    failures.append((path, name, value[:10], answer.status_code))
    assert failures == []


def test_a_citation_of_repeated_annexes_is_read_at_once_and_the_rest_api_bounds_its_length(client):
    from api import pinpoint

    started = time.process_time()
    assert pinpoint.read("annex " * 2000) is None
    assert pinpoint.split("annex " * 50 + "NDPA") is not None
    assert time.process_time() - started < 1
    assert pinpoint.read("Annex 2, article 4") == ("annex:2", "art:4")
    assert client.get("/api/citations/" + quote("annex " * 60)).status_code == 422
    assert client.get("/site/v1/search", params={"page": "²"}).status_code == 400


def test_connect_page_serves_200_and_docs_mcp_redirects_308_to_ai_tools(
    catalogue, store, tmp_path, monkeypatch
):
    store.save(catalogue)
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "index.html").write_text("<h1>Open Alvary</h1>")
    monkeypatch.delenv("PUBLIC_DOMAIN", raising=False)
    monkeypatch.delenv("ALVARY_SITE_ORIGIN", raising=False)
    client = TestClient(create_service(store, tmp_path, frontend=tmp_path / "web"))
    connect = client.get("/connect")
    assert connect.status_code == 200 and connect.text == "<h1>Open Alvary</h1>"
    assert "/connect</loc>" in client.get("/sitemap.xml").text
    for path in ("/docs/mcp", "/docs/mcp/"):
        moved = client.get(path, follow_redirects=False)
        assert moved.status_code == 308 and moved.headers["location"] == "http://testserver/docs/ai-tools"

    # With PUBLIC_DOMAIN set, even requests arriving on the API host go straight to the site origin (no double-hop).
    monkeypatch.setenv("PUBLIC_DOMAIN", "open.alvary.ai")
    monkeypatch.setenv("ALVARY_API_ORIGIN", "https://api.open.alvary.ai")
    prod_client = TestClient(create_service(store, tmp_path, frontend=tmp_path / "web"))
    for path in ("/docs/mcp", "/docs/mcp/"):
        moved = prod_client.get(path, headers={"host": "api.open.alvary.ai"}, follow_redirects=False)
        assert moved.status_code == 308
        assert moved.headers["location"] == "https://open.alvary.ai/docs/ai-tools"
