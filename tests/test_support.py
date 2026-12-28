"""API-07: every operation has a support entry, the inventory is what the code serves, and the guides show
the level. A design that is not built is never shown as something to call."""

import json

import pytest

from api import support
from api.mcp import TOOLS
from api.store import ROOT
from api.v1 import CLASSES, PUBLIC_PATHS

DOCS = ROOT / "web" / "src" / "docs"
SPEC = json.loads((DOCS / "data" / "openapi.json").read_text())
FIXTURES = ROOT / "tests" / "fixtures" / "contracts"
BY_ID = {
    operation["operationId"]: (f"{method.upper()} {path}", operation)
    for path, methods in SPEC["paths"].items()
    for method, operation in methods.items()
}


def test_the_written_inventory_is_what_the_code_serves():
    from scripts.docs_reference import INVENTORY, documents

    written = documents()
    assert (DOCS / "data" / INVENTORY).resolve() == ROOT / "api" / "inventory.json"
    assert (ROOT / "api" / "inventory.json").read_text() == written[INVENTORY]
    assert (DOCS / "data" / "support.json").read_text() == written["support.json"]


def test_each_entry_has_everything_the_inventory_asks_for():
    whole = json.loads((ROOT / "api" / "inventory.json").read_text())
    needed = {"request", "audience", "permission", "body", "answer", "limits", "errors", "owner", "backup",
              "data_revision", "state"}  # fmt: skip
    for kind in ("rest", "mcp"):
        for name, entry in whole[kind].items():
            assert needed <= entry.keys(), name
            assert entry["state"] in support.STATES and entry["state"] != "unavailable", name
            assert entry.get("fallback") in {None, *whole[kind]} and entry.get("fallback") != name, name
            assert ("why" in entry) is (entry["state"] != "supported"), name
            assert ("retires" in entry) is (entry["state"] == "retiring"), name
    assert whole["rest"].keys() == BY_ID.keys() and whole["mcp"].keys() == {t["name"] for t in TOOLS}
    assert whole["units"]["rest"]["deadline_seconds"] is None  # none is promised, so none is stated


def test_the_permission_stated_is_the_one_checked():
    whole = json.loads((ROOT / "api" / "inventory.json").read_text())["rest"]
    for name, (request, _) in BY_ID.items():
        path = request.split(" ", 1)[1]
        asked = (
            "none" if path in PUBLIC_PATHS else next((c for p, c in CLASSES if path.startswith(p)), "rest")
        )
        assert whole[name]["permission"] == asked, name


def test_nothing_of_the_last_supported_release_became_a_preview():
    rest = json.loads((FIXTURES / "rest-surface-0c07de3e.json").read_text())
    tools = json.loads((FIXTURES / "tools-surface-0c07de3e.json").read_text())
    for name, (request, _) in BY_ID.items():
        if request in rest:
            assert support.REST[name].state in ("supported", "retiring"), name
    assert all(support.TOOLS[name].state in ("supported", "retiring") for name in tools)


@pytest.mark.parametrize("change", ["a route with no entry", "an entry with no route"])
def test_a_missing_entry_stops_the_inventory(monkeypatch, change):
    entries = dict(support.REST)
    if change == "a route with no entry":
        del entries["search"]
    else:
        entries["get_path"] = support.Entry(support.CATALOGUE)
    monkeypatch.setattr(support, "REST", entries)
    with pytest.raises(ValueError, match="search" if "no entry" in change else "get_path"):
        support.inventory(SPEC, TOOLS, {}, [])


def test_a_design_is_in_no_guide_example_or_document():
    assert support.DESIGNS and all(e.state == "unavailable" and e.why for e in support.DESIGNS.values())
    given = json.dumps(support.shown()) + (DOCS / "data" / "openapi.json").read_text()
    given += (DOCS / "data" / "examples.json").read_text()
    assert not [name for name in support.DESIGNS if name in given] and '"unavailable"' not in json.dumps(
        support.shown()
    )
    for _, operation in BY_ID.values():
        assert operation["x-support"] == support.shown()["rest"][operation["operationId"]]
