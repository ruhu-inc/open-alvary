"""AT05 via the existing publisher, REST, and JSON-RPC ports."""

import json

from fastapi.testclient import TestClient
from test_v1_text import publish_act, withdraw

from api.main import create_app
from api.v1 import create_v1_app
from demo.quality.corrections import BODY, RAW
from workbench.structure_edits import corrected


def call(client, name, **arguments):
    return client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    ).json()["result"]


def test_exact_corrected_span_all_ports(store, tmp_path):
    _, version, nodes = publish_act(
        store,
        [{"kind": "paragraph", "text": BODY}],
        correction=lambda t: corrected(t, [{"start_section": 101}]),
    )
    assert version.canonical_text.encode() == RAW
    assert "sec_5" not in nodes and nodes["sec_2"].end_byte == 101
    anchor = nodes["sec_3"].id
    rest = TestClient(create_v1_app(store, tmp_path, lambda: []))
    mcp = TestClient(create_app(store, tmp_path))
    response = call(mcp, "get_anchor", anchor_id=anchor)
    assert not response["isError"], response
    for answer in (rest.get(f"/anchors/{anchor}").json(), json.loads(response["content"][0]["text"])):
        assert (answer["start_byte"], answer["end_byte"]) == (101, 133)
        assert answer["text"].encode() == RAW[101:133]
    withdraw(store)
    assert rest.get(f"/anchors/{anchor}").status_code in (403, 404, 410)
    gone = call(mcp, "get_anchor", anchor_id=anchor)
    assert gone["isError"] and "commences" not in str(gone)
