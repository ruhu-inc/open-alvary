"""The API reference's example requests and answers (web/src/docs/data/examples.json): each request
is sent to the real REST v1 routes, in memory, over the Nigerian catalogue (ingestion/catalogue),
the records the live catalogue holds, and the answer is recorded, shortened where a list is long.

The change feed needs PostgreSQL. Given a migrated, seeded scratch database, the script makes one
illustrative correction there and records the feed's answers, labelled as examples; never give it a
real database. Without one, the feed's answers recorded before are kept.

No text is public yet, so the text routes (a text search, an evidence pack, a check, an anchor, a
text's structure and a record's editions) are recorded over one invented Act, published in another
migrated, empty scratch database and labelled as an illustration. Without one, the answers recorded
before are kept.

    python -m scripts.docs_examples [--changes postgresql+psycopg://.../scratch]
                                    [--texts postgresql+psycopg://.../scratch_texts]
"""

import hashlib
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from urllib.parse import quote, urlencode

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from accounts.store import listed_plans
from api.mcp import TOOLS
from api.store import ROOT, Store, metadata
from api.v1 import create_v1_app
from operations import publish
from schema.models import Authority, Corpus, Jurisdiction, Language, RightsRecord, Source
from scripts.docs_reference import DATA
from workbench import publication

CATALOGUE = ROOT / "ingestion" / "catalogue" / "ng.json"

# operation ID → (path values, query). Real records, so every example works against the live API.
REQUESTS: dict[str, tuple[dict[str, str], list[tuple[str, str]]]] = {
    "search": ({}, [("q", "freedom of information"), ("jurisdiction", "ng"), ("limit", "5")]),
    "list_sources": ({}, [("jurisdiction", "ng"), ("limit", "2")]),
    "get_source": ({"source_id": "ng-foi-act-2011"}, []),
    "get_versions": ({"source_id": "ng-foi-act-2011"}, []),
    "get_rights": ({"source_id": "ng-foi-act-2011"}, []),
    "get_relationships": ({"source_id": "ng-isa-2007"}, []),
    "resolve_citation": ({"citation": "FOI Act 2011"}, []),
    "list_jurisdictions": ({}, []),
    "get_jurisdiction": ({"jurisdiction_id": "sn"}, [("as_of", "2026-01-01")]),
    "get_coverage": ({}, []),
    "list_court_registers": ({}, []),
    "get_court_register": ({"jurisdiction": "ke"}, []),
    # No series is published yet, so these answers are an illustration with invented names (kept from
    # web/src/docs/data/examples.json, where they are written by hand), and {series_id} stays in the address.
    "list_series": ({}, [("jurisdiction", "ng")]),
    "get_series": ({}, []),
    "search_text": ({}, [("q", "personal data consent"), ("jurisdiction", "ng")]),
    "retrieve_evidence": ({}, [("q", "when must a data controller report a breach"), ("jurisdiction", "ng")]),
    "check_currentness": ({}, []),
    "get_expressions": ({}, []),
    # No public text exists yet to name, so these leave {version_id} and {anchor_id} in the address, and
    # the reference says where to find one.
    "get_version_text": ({}, []),
    "get_version_structure": ({}, [("limit", "100")]),
    "get_anchor": ({}, []),
    "get_rights_history": ({"source_id": "ng-foi-act-2011"}, []),
    "list_releases": ({}, []),
    "get_bulk_file": (
        {"release_id": "2026-10-05", "jurisdiction": "ng", "mode": "corpus", "filename": "manifest.json"},
        [],
    ),
    "list_plans": ({}, []),
    "get_quota_policy": ({}, []),
    "list_changes": ({}, [("jurisdiction", "ng"), ("limit", "10")]),
    "list_recent_changes": ({}, [("jurisdiction", "ng")]),
    "get_atom_feed": ({}, [("jurisdiction", "ng")]),
    "get_rss_feed": ({}, [("jurisdiction", "ng")]),
}
# operation ID → an example request body, valid for the route's request model (tests/test_docs.py). The
# IDs and hash are examples, in the form the API gives them.
BODIES: dict[str, dict] = {
    "check_currentness": {
        "items": [
            {
                "anchor_id": "nod_5b1d2c3e-8f4a-4d6b-9c7e-1a2b3c4d5e6f",
                "span_hash": "50d858e0985ecc7f60418aaf0cc5ab587f42c2570a884095a9e8ccacd0f6545c",
            },
            {
                "version_id": "ver_0c9e8d7f-6a5b-4c3d-8e2f-1a0b9c8d7e6f",
                "locator": "sec_40__subsec_2",
                "as_of": "2026-01-01",
                "jurisdiction": "ng",
            },
        ]
    }
}
# Recorded over the invented Act with --texts; kept from before without it.
TEXTS = {"search_text", "retrieve_evidence", "check_currentness", "get_anchor", "get_version_structure",
         "get_expressions"}  # fmt: skip
RECORDED = {"search", "list_sources", "get_source", "get_versions", "get_rights", "get_relationships",
            "resolve_citation", "list_jurisdictions", "get_jurisdiction", "get_coverage", "list_releases",
            "list_plans", "get_quota_policy", "list_court_registers", "get_court_register",
            "get_rights_history"}  # fmt: skip
MEMBERSHIP_NOTE = (
    "No membership has been reviewed yet, so the answer is `unknown`. Once one is, `items` lists it with its "
    "first and last day and their bounds, its basis, its evidence, who reviewed it and any suspensions; "
    "`uncertain` lists one whose uncertain first or last day may fall on `as_of`."
)


def shorten(operation: str, answer):
    if operation == "list_plans":
        return {"tiers": answer["tiers"][:2]}
    if operation == "get_court_register":
        return answer | {key: answer[key][:2] for key in ("courts", "relations")}
    if operation == "list_releases":
        return [
            {**r, "files": dict(list(r["files"].items())[:2])} if isinstance(r.get("files"), dict) else r
            for r in answer
        ]
    return answer


CHANGE_NOTE = (
    "An example: one catalogue correction, recorded in a scratch copy of the catalogue. Your answers "
    "carry the changes recorded since you started following."
)


def short_token(value):
    return value[:20] + "…" if isinstance(value, str) and len(value) > 24 else value


def change_examples(url: str) -> dict[str, dict]:
    """The feed's answers after one correction, in a scratch PostgreSQL copy (the name must say so)."""
    assert "scratch" in url or "example" in url or "guide" in url, "a scratch database only"
    os.environ |= {"PUBLIC_DOMAIN": "open.alvary.ai", "ALVARY_ACCOUNTS": "1"}
    os.environ.setdefault("ALVARY_API_ORIGIN", "https://api.open.alvary.ai")
    engine = create_engine(url)
    store = Store(engine)
    corpus = store.load()
    record = next(s for s in corpus.sources if s.id == "ng-foi-act-2011")
    summary = (record.summary or "").replace("Gives everyone", "Gives every person")
    if summary == record.summary:
        summary = summary.replace("Gives every person", "Gives everyone")
    corpus.sources[corpus.sources.index(record)] = record.model_copy(update={"summary": summary})
    store.save(corpus)
    client = TestClient(create_v1_app(store, ROOT / "releases", lambda: []))
    page = client.get("/changes?jurisdiction=ng&limit=10")
    page.raise_for_status()
    events = page.json()["events"][-1:]
    answer = page.json() | {"events": events}
    for key in ("resume_token", "next_cursor"):
        if key in answer:
            answer[key] = short_token(answer[key])
    recent = client.get("/changes/recent?jurisdiction=ng").json()
    coverage = client.get("/change-coverage").json()
    engine.dispose()
    return {
        "list_changes": {"answer": answer, "note": CHANGE_NOTE},
        "get_change": {"answer": events[0], "note": CHANGE_NOTE},
        "list_recent_changes": {"answer": {"events": recent["events"][:1]}, "note": CHANGE_NOTE},
        "get_change_coverage": {"answer": coverage},
    }


TEXT_NOTE = (
    "An illustration: an invented Act, published in a scratch copy of the catalogue, not a law Open Alvary "
    "holds. Your answers hold the texts published for your request."
)
EXAMPLE_WORK = "ng-example-data-act-2023"
EXAMPLE_TITLE = "Example Data Protection Act, 2023"
# The invented Act's words, as the reader gives them: headings, paragraphs and their marginal notes.
EXAMPLE_UNITS = [
    {"kind": "heading", "text": "EXAMPLE DATA PROTECTION ACT, 2023"},
    {"kind": "paragraph", "text": "ENACTED by the National Assembly —"},
    {"kind": "paragraph", "text": "1. In this Act —", "notes": ["Interpretation"]},
    {"kind": "paragraph", "text": "“data controller” means a person who decides why and how personal data is processed;"},
    {"kind": "paragraph", "text": "“personal data breach” means a breach of security that leads to the loss or disclosure of personal data."},
    {"kind": "paragraph", "text": "2. (1) A data controller shall process personal data only with the consent of the data subject or on another lawful basis.", "notes": ["Lawful processing"]},
    {"kind": "paragraph", "text": "(2) Consent is given freely, for a specific purpose, and may be withdrawn at any time."},
    {"kind": "paragraph", "text": "3. (1) A data controller shall report a personal data breach to the Commission within 72 hours of becoming aware of it.", "notes": ["Reporting a breach"]},
    {"kind": "paragraph", "text": "(2) Where the breach is likely to harm data subjects, the data controller shall also inform them without delay."},
]  # fmt: skip


def publish_example(store: Store) -> None:
    """The invented Act, catalogued and published through operations.publish as a reviewed text is."""
    store.save(
        Corpus(
            jurisdictions=[Jurisdiction(id="ng", name="Nigeria", country_code="NG", languages=["en"])],
            authorities=[
                Authority(
                    id="ng-nass", jurisdiction_id="ng", name="National Assembly", kind="legislature",
                    official_url="https://nass.gov.ng/",
                )
            ],
            languages=[Language(id="en", name="English", tag="en")],
            sources=[
                Source(
                    id=EXAMPLE_WORK, jurisdiction_id="ng", authority_id="ng-nass", title=EXAMPLE_TITLE,
                    document_type="act", canonical_url="https://www.nass.gov.ng/example-data-act.pdf",
                    citation=EXAMPLE_TITLE, language="en", year=2023,
                )
            ],
            rights=[
                RightsRecord(
                    id=f"rights-{EXAMPLE_WORK}", source_id=EXAMPLE_WORK, metadata_public=True,
                    metadata_basis="Independently authored catalogue entry",
                )
            ],
        )
    )  # fmt: skip
    now = datetime.now(UTC).replace(microsecond=0)
    decision = {
        "document_types": ["act"],
        "rights_holder": "Federal Republic of Nigeria",
        "licence": "Not eligible for copyright (Copyright Act 2022, s. 3(b))",
        "licence_url": None,
        "attribution_required": False,
        "attribution_text": None,
        "database_rights_notes": "No database right is claimed in the texts.",
        "privacy_status": "cleared",
        "basis": "Official legislative texts are not eligible for copyright in Nigeria.",
        "evidence": ["https://www.copyright.gov.ng/copyright-act-2022"],
        "decided_by": "Example Reviewer",
        "decided_at": (now - timedelta(minutes=1)).isoformat(),
        "expires_at": (now + timedelta(days=365)).isoformat(),
    }
    text = publication.build(
        {"id": EXAMPLE_WORK, "jurisdiction": "ng", "type": "act"}, [{"page": 1, "units": EXAMPLE_UNITS}]
    )
    item = publish.ApprovedText(
        document_id=EXAMPLE_WORK, work=EXAMPLE_WORK, language="en", document_type="act", text=text,
        approver="Example Reviewer", approved_at=now - timedelta(minutes=5),
        provenance={
            "url": "https://www.nass.gov.ng/example-data-act.pdf",
            "retrieved_at": "2026-10-09T06:41:17+00:00",
            "sha256": hashlib.sha256(b"an invented Act").hexdigest(),
        },
    )  # fmt: skip
    publish.publish_texts(store, "ng", publish.Texts(approved=[item]), decision)


def text_examples(url: str) -> dict[str, dict]:
    """The text routes' answers over the invented Act, in an empty scratch PostgreSQL copy (the name must
    say so): the same requests as REQUESTS, and a check of the parts the evidence pack cites."""
    assert "scratch" in url or "example" in url, "a scratch database only"
    engine = create_engine(url)
    store = Store(engine)
    publish_example(store)
    client = TestClient(create_v1_app(store, ROOT / "releases", lambda: []))

    def get(path: str, query: list[tuple[str, str]]):
        response = client.get(path + ("?" + urlencode(query) if query else ""))
        response.raise_for_status()
        return response.json()

    examples: dict[str, dict] = {}
    for operation, path in (("search_text", "/search/text"), ("retrieve_evidence", "/retrieve")):
        examples[operation] = {"answer": get(path, REQUESTS[operation][1])}
    first = examples["retrieve_evidence"]["answer"]["evidence"][0]
    version_id = first["version_id"]
    body = {
        "items": [
            {"anchor_id": first["anchor_id"], "span_hash": first["span_hash"]},
            {
                "version_id": version_id,
                "locator": first["locator"],
                "as_of": "2026-01-01",
                "jurisdiction": "ng",
            },
        ]
    }
    check = client.post("/currentness", json=body)
    check.raise_for_status()
    examples["check_currentness"] = {"body": body, "answer": check.json()}
    examples["get_anchor"] = {"answer": get(f"/anchors/{quote(first['anchor_id'], safe='')}", [])}
    structure = get(f"/versions/{quote(version_id, safe='')}/structure", REQUESTS["get_version_structure"][1])
    examples["get_version_structure"] = {"answer": structure | {"items": structure["items"][:3]}}
    examples["get_expressions"] = {"answer": get(f"/sources/{EXAMPLE_WORK}/expressions", [])}
    engine.dispose()
    pack = examples["retrieve_evidence"]["answer"]
    examples["retrieve_evidence"]["answer"] = pack | {"evidence": pack["evidence"][:2]}
    shortened = {"get_version_structure": " Shortened to its first parts.", "retrieve_evidence": " Shortened to "
                 "its first two units."}  # fmt: skip
    for operation, example in examples.items():
        example["note"] = TEXT_NOTE + shortened.get(operation, "")
    return examples


COURTS_NOTE = (
    "Shortened to its first courts and relations. The register is a proposal: no entry has been reviewed "
    "yet, so every `relation` is `unknown`; `recorded` is what a legally qualified reviewer will check "
    "against the words in `rests_on`."
)
RELATIONS_NOTE = (
    "An example, with the repeal marked as checked by a reviewer: a link is listed once a reviewer has "
    "checked it against the official text."
)


def main() -> None:
    corpus = Corpus.model_validate(json.loads(CATALOGUE.read_text()))
    # The history example shows a checked link: a link is public only once a reviewer checks it.
    unchecked = any(not a.verified for a in corpus.amendments)
    corpus.amendments = [a.model_copy(update={"verified": True}) for a in corpus.amendments]
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    metadata.create_all(engine)
    store = Store(engine)
    store.save(corpus)
    plans = listed_plans()
    spec = json.loads((DATA / "openapi.json").read_text())
    paths = {next(iter(methods.values()))["operationId"]: path for path, methods in spec["paths"].items()}
    client = TestClient(create_v1_app(store, ROOT / "releases", lambda: plans))
    examples: dict[str, dict] = {}
    for operation, (values, query) in REQUESTS.items():
        example: dict = {"path": values, "query": [list(pair) for pair in query]}
        if operation in BODIES:
            example["body"] = BODIES[operation]
        if operation in RECORDED:
            path = paths[operation]
            for name, value in values.items():
                path = path.replace("{" + name + "}", quote(value, safe=""))
            response = client.get(path + ("?" + urlencode(query) if query else ""))
            response.raise_for_status()
            example["answer"] = shorten(operation, response.json())
            if operation == "get_relationships" and unchecked:
                example["note"] = RELATIONS_NOTE
            if operation == "get_jurisdiction" and example["answer"]["member_of"]["status"] == "unknown":
                example["note"] = MEMBERSHIP_NOTE
            if operation == "get_court_register" and example["answer"]["review_state"] == "unreviewed":
                example["note"] = COURTS_NOTE
        examples[operation] = example
    if "--texts" in sys.argv:
        for operation, recorded in text_examples(sys.argv[sys.argv.index("--texts") + 1]).items():
            examples[operation] = examples[operation] | recorded
    if "--changes" in sys.argv:
        for operation, recorded in change_examples(sys.argv[sys.argv.index("--changes") + 1]).items():
            examples[operation] = examples.get(operation, {"path": {}, "query": []}) | recorded
    elif (DATA / "examples.json").exists():  # the feed's answers recorded before are kept
        before = json.loads((DATA / "examples.json").read_text())
        for operation, recorded in before.items():
            if operation in paths and operation not in RECORDED and "answer" in recorded:
                if operation in TEXTS and "--texts" in sys.argv:
                    continue
                examples[operation] = examples.get(operation, {"path": {}, "query": []}) | {
                    k: v for k, v in recorded.items() if k in ("answer", "note", "body")
                }
    examples["mcp:search_catalogue"] = {"arguments": {"query": "freedom of information", "limit": 3}}
    assert {t["name"] for t in TOOLS} >= {"search_catalogue"}
    (DATA / "examples.json").write_text(json.dumps(examples, indent=2, ensure_ascii=False) + "\n")
    print("Recorded", ", ".join(sorted(k for k, v in examples.items() if "answer" in v)))


if __name__ == "__main__":
    main()
