"""S2 M7 step 6 on PostgreSQL (AR23): the inventory's head under copies that start at once."""

import pytest
from test_c6_t23_inventory_fixtures import collection, everything, generations, instance, world
from test_postgres_multi_agent import scratch_url as scratch_url  # noqa: F401
from test_postgres_multi_agent import together

from workbench import content, inventory

pytestmark = pytest.mark.postgres


def test_copies_starting_at_once_expose_one_generation(tmp_path, monkeypatch, scratch_url):  # noqa: F811
    store, _place, _entries = world(tmp_path, monkeypatch, url=scratch_url)
    libraries = [content.Library(tmp_path / "first", tolerant=True) for _ in range(6)]
    found = together(6, lambda n: inventory.refresh(store, libraries[n]))
    assert all(isinstance(status, inventory.Status) for status in found), found
    # Whichever copy wrote first, one generation is exposed and every copy serves it.
    verified = [gid for gid, state in generations(store) if state == "verified"]
    assert len(verified) == 1
    assert {(s.state, s.generation) for s in found} == {("current", verified[0])}


def test_the_oracle_and_a_partial_manifest_on_postgresql(tmp_path, monkeypatch, scratch_url):  # noqa: F811
    store, place, entries = world(tmp_path, monkeypatch, url=scratch_url)
    before = everything(instance(tmp_path, store))
    assert everything(instance(tmp_path, store)) == before
    collection(place, entries[:6], "rw-test")
    client = instance(tmp_path, store)
    assert everything(client) == before
    assert client.get("/api/queue").json()["inventory"]["state"] == "updating"


def test_a_long_collection_folder_fits_on_postgresql(tmp_path, monkeypatch, scratch_url):  # noqa: F811
    """F6: the collection's key is its folder, stored whole (it was VARCHAR(160))."""
    deep = tmp_path.joinpath(*(["a-rather-long-folder-name"] * 10))
    deep.mkdir(parents=True)
    store, _place, _entries = world(deep, monkeypatch, url=scratch_url)
    assert len(str(deep / "rw")) > 235
    assert instance(deep, store).get("/api/queue").json()["inventory"]["state"] == "current"


def test_copies_starting_at_once_leave_no_generation_building(tmp_path, monkeypatch, scratch_url):  # noqa: F811
    """F7: on PostgreSQL too, a copy that lost the race marks its generation refused."""
    store, _place, _entries = world(tmp_path, monkeypatch, url=scratch_url)
    libraries = [content.Library(tmp_path / "first", tolerant=True) for _ in range(6)]
    together(6, lambda n: inventory.refresh(store, libraries[n]))
    assert "building" not in [state for _, state in generations(store)]
