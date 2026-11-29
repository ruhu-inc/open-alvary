"""Read-only checks against a running pilot; never submits data or changes rights."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

import httpx

from api.release_adapter import holds_text

RELEASES = Path(__file__).resolve().parent.parent / "releases"

SECURITY_HEADERS = [
    "content-security-policy",
    "x-content-type-options",
    "referrer-policy",
    "permissions-policy",
]


def verify_releases(client):
    """Every committed release is served exactly as its manifest says, or refused for the right reason.

    A release names the catalogue records as they stood when it was made. When the catalogue changes
    a record since (the FOI Act's status became "current" on 28 November 2026), the service withdraws
    the release rather than serve what is no longer true, so none may be listed. Then each must be
    refused: 410 when withdrawn, 404 when it holds full text, which is never a public download.
    """
    committed = sorted(path.parent for path in RELEASES.glob("*/*/*/manifest.json"))
    assert committed, "No release is committed under releases/"
    manifests = client.get("/api/releases").json()
    listed = {tuple(manifest["download_base"].rstrip("/").split("/")[-3:]) for manifest in manifests}
    for manifest in manifests:
        base = "/api" + manifest["download_base"]
        for name, details in manifest["files"].items():
            response = client.get(base + "/" + name)
            response.raise_for_status()
            assert sha256(response.content).hexdigest() == details["sha256"], name
    for directory in committed:
        parts = directory.relative_to(RELEASES).parts
        if parts in listed:
            continue
        response = client.get("/api/releases/" + "/".join(parts) + "/manifest.json")
        expected = 404 if holds_text(json.loads((directory / "manifest.json").read_text())) else 410
        assert response.status_code == expected, (
            f"Release {'/'.join(parts)} is not listed, so it must be refused with {expected}, "
            f"not {response.status_code}"
        )


def verify(base_url):
    with httpx.Client(base_url=base_url.rstrip("/"), timeout=15, follow_redirects=True) as client:
        home = client.get("/")
        home.raise_for_status()
        assert "Open Alvary" in home.text, "Homepage is missing project identity"
        for response in [home, client.get("/api/healthz")]:
            for header in SECURITY_HEADERS:
                assert header in response.headers, f"{response.url.path} lacks {header}"
        assert client.get("/api/healthz").json() == {"status": "ok"}
        coverage = client.get("/api/coverage")
        coverage.raise_for_status()
        assert coverage.json()["catalogued_sources"] >= 4
        assert coverage.json()["open_full_text_sources"] == 0, "Initial pilot must not imply cleared text"
        sources = client.get("/api/search", params={"q": "freedom"}).json()
        assert any(s["id"] == "ng-foi-act-2011" for s in sources["items"])
        versions = client.get("/api/sources/ng-foi-act-2011/versions").json()
        assert versions["items"] == []
        verify_releases(client)
        initialize = client.post(
            "/api/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-06-18"},
            },
        )
        assert initialize.json()["result"]["serverInfo"]["name"] == "open-alvary", "MCP endpoint unavailable"
        assert client.post("/api/sources", json={}).status_code == 405, "Writes must stay refused"
        print(
            "PASS: homepage, security headers, MCP, health, pilot counts, search, withheld text and release hashes"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("base_url")
    verify(parser.parse_args().base_url)
