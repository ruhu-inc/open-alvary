"""The developer documentation (web/src/docs): every link leads to a page and heading that exist,
every picture is the size the pages say, every Python example is valid Python, every recorded
example answer is what the API's own models accept, and the sitemap lists the pages."""

import ast
import json
import re
import struct
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import TypeAdapter

from api.service import create_service, docs_pages
from api.v1 import create_v1_app
from schema import public

WEB = Path(__file__).resolve().parents[1] / "web"
DOCS = WEB / "src" / "docs"
CONTENT = {path.stem: path.read_text() for path in (DOCS / "content").glob("*.md")}
SPEC = json.loads((DOCS / "data" / "openapi.json").read_text())
TOOLS = json.loads((DOCS / "data" / "mcp-tools.json").read_text())
EXAMPLES = json.loads((DOCS / "data" / "examples.json").read_text())
ERROR_CODES = re.findall(r'\d{3},\s*"([a-z_]+)"', (DOCS / "errors.ts").read_text())


def slugify(text: str) -> str:
    # As markdown.ts: lower case, no backticks, runs of other characters become one hyphen.
    return re.sub(r"[\W_]+", "-", text.lower().replace("`", "")).strip("-")


def anchors(markdown: str) -> set[str]:
    found = set()
    for line in re.sub(r"```.*?```", "", markdown, flags=re.S).splitlines():
        heading = re.match(r"^#{1,4}\s+(.*?)(?:\s+\{#([\w-]+)\})?\s*$", line)
        if heading:
            found.add(heading[2] or slugify(re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", heading[1])))
    return found


def pages() -> dict[str, set[str] | None]:
    """Every page's slug, with the headings links may point to (None: not checked)."""
    found: dict[str, set[str] | None] = {
        ("" if name == "index" else name): anchors(text) for name, text in CONTENT.items()
    }
    found["errors"] = set(ERROR_CODES)
    found["api/mcp"] = {tool["name"] for tool in TOOLS}
    for methods in SPEC["paths"].values():
        found["api/" + next(iter(methods.values()))["operationId"].replace("_", "-")] = None
    return found


def test_every_link_leads_to_a_page_and_heading_that_exist():
    known = pages()
    broken = []
    for name, text in CONTENT.items():
        here = "" if name == "index" else name
        for target in re.findall(r"\]\((/docs[^)\s]*|#[^)\s]+)\)", text):
            path, _, anchor = target.partition("#")
            slug = here if not path else path.removeprefix("/docs").strip("/")
            if slug not in known:
                broken.append(f"{name}: {target}")
            elif anchor and known[slug] is not None and anchor not in known[slug]:
                broken.append(f"{name}: {target} (no such heading)")
    assert not broken, broken


def test_every_picture_is_the_size_the_pages_say():
    declared = {
        name: (int(w), int(h))
        for name, w, h in re.findall(r'"?([\w-]+)"?: \[(\d+), (\d+)\]', (DOCS / "images.ts").read_text())
    }
    assert declared
    used = {name for text in CONTENT.values() for name in re.findall(r"\(/guide/([\w-]+)\.webp\)", text)}
    assert used <= set(declared), used - set(declared)
    for name, (width, height) in declared.items():
        data = (WEB / "public" / "guide" / f"{name}.webp").read_bytes()[:30]
        if data[12:16] == b"VP8X":  # extended WebP: 24-bit sizes, less one
            w, h = int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
        else:
            assert data[12:16] == b"VP8 ", name
            w, h = struct.unpack("<HH", data[26:30])
        assert ((w & 0x3FFF) // 2, (h & 0x3FFF) // 2) == (width, height), name


def test_every_python_example_is_valid_python():
    for name, text in CONTENT.items():
        for block in re.findall(r"^```python\n(.*?)\n```$", text, flags=re.S | re.M):
            ast.parse(block, filename=f"{name}.md")


@pytest.fixture
def v1(store, tmp_path):
    return create_v1_app(store, tmp_path, lambda: [])


def test_recorded_answers_are_what_the_api_answers(v1):
    operations = {next(iter(methods.values()))["operationId"] for methods in SPEC["paths"].values()}
    assert {key for key in EXAMPLES if not key.startswith("mcp:")} <= operations
    models = {
        route.operation_id or route.name: route.response_model
        for route in v1.routes
        if getattr(route, "response_model", None) is not None
    }
    by_path = {path: next(iter(methods.values()))["operationId"] for path, methods in SPEC["paths"].items()}
    checked = 0
    for route in v1.routes:
        operation = by_path.get(getattr(route, "path", None))
        model = getattr(route, "response_model", None)
        if operation in EXAMPLES and model is not None and "answer" in EXAMPLES[operation]:
            TypeAdapter(model).validate_python(EXAMPLES[operation]["answer"])
            checked += 1
    assert models and checked >= 7


def test_example_requests_send_what_each_route_requires():
    # The reference's example for each route works as written: every required query parameter is in it,
    # and a request body is valid for the route's own model.
    for methods in SPEC["paths"].values():
        [(method, operation)] = methods.items()
        example = EXAMPLES.get(operation["operationId"], {})
        sent = {name for name, _ in example.get("query", [])}
        required = {
            p["name"] for p in operation.get("parameters", []) if p["in"] == "query" and p.get("required")
        }
        assert required <= sent, (operation["operationId"], required - sent)
        if method == "post":
            assert "body" in example, operation["operationId"]
            ref = operation["requestBody"]["content"]["application/json"]["schema"]["$ref"].split("/")[-1]
            TypeAdapter(getattr(public, ref)).validate_python(example["body"])


def test_the_sitemap_lists_the_documentation(catalogue, store, tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "index.json").write_text(json.dumps(["/docs", "/docs/quickstart"]))
    assert docs_pages(tmp_path) == ["/docs", "/docs/quickstart"]
    assert docs_pages(None) == [] and docs_pages(tmp_path / "missing") == []
    store.save(catalogue)
    sitemap = TestClient(create_service(store, tmp_path, frontend=tmp_path)).get("/sitemap.xml").text
    assert "/docs/quickstart</loc>" in sitemap


def test_pictures_and_markdown_are_served_as_what_they_are(store, tmp_path):
    (tmp_path / "guide").mkdir()
    (tmp_path / "guide" / "x.webp").write_bytes(b"RIFF....WEBPVP8 ")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "x.md").write_text("# X\n")
    client = TestClient(create_service(store, tmp_path, frontend=tmp_path))
    assert client.get("/guide/x.webp").headers["content-type"] == "image/webp"
    assert client.get("/docs/x.md").headers["content-type"].startswith("text/markdown")


def test_mcp_tools_json_matches_api_mcp():
    from scripts.docs_reference import documents

    assert (DOCS / "data" / "mcp-tools.json").read_text() == documents()["mcp-tools.json"]


def test_no_description_says_a_changed_part_stays_in_force():
    """A repeal is a change too: what the API, the AI tools and these pages say of changed parts must not
    claim they stay in force (the record page was corrected in 2b4c2e80)."""
    from scripts.docs_reference import documents

    # The changelog keeps what its entry of 7 December 2026 said, marked as corrected: nowhere else.
    assert len(CORRECTED.findall(CONTENT["changelog"])) == 1
    pages = [CORRECTED.sub("", text) if name == "changelog" else text for name, text in CONTENT.items()]
    said = [documents()["openapi.json"], documents()["mcp-tools.json"], *pages]
    for text in said:
        assert not re.search(r"changed part (?:stays|is still) in force|part stays in force", text)
    changes = next(t for t in TOOLS if t["name"] == "get_legal_changes")["description"]
    assert "A repealed part may no longer be in force" in changes and "check_currentness" in changes


# The changelog's entry of 7 December 2026 as it was published, and the mark that it was wrong.
CORRECTED = re.compile(
    r"A changed part stays in force: `currentness` is unchanged\. \(Corrected on [^)]*: this sentence was "
    r"wrong\. See that entry\.\)"
)


def _plain(text: str) -> str:
    return text.replace("`", "")


def _said_of_changes() -> dict[str, str]:
    """Every place that tells a caller what `unapplied_changes` means or what later changes do to a part:
    the server instructions, the tool and route that list changes, the three fields, and the Records
    page's note."""
    from api.mcp import INSTRUCTIONS
    from scripts.docs_reference import documents

    spec = json.loads(documents()["openapi.json"])
    tools = json.loads(documents()["mcp-tools.json"])
    said = {
        "MCP instructions": INSTRUCTIONS,
        "MCP get_legal_changes": next(t for t in tools if t["name"] == "get_legal_changes")["description"],
        "Records page": next(
            line for line in CONTENT["records"].splitlines() if line.startswith("> Note: A repealed part")
        ),
    }
    for methods in spec["paths"].values():
        for operation in methods.values():
            if operation["operationId"] == "get_legal_changes":
                said["REST get_legal_changes"] = operation["description"]
    for name, schema in spec["components"]["schemas"].items():
        field = schema.get("properties", {}).get("unapplied_changes")
        if field is not None:
            said[f"{name}.unapplied_changes"] = field["description"]
    return said


def test_every_description_of_later_changes_carries_the_shared_wording():
    """One wording, wherever later changes to a part are described: true of a repeal, a substitution, an
    amendment of words, a renumbering and an insertion next to the part."""
    from api.openapi_docs import CHANGED_PART, CURRENTNESS_BASIS

    said = _said_of_changes()
    assert {"REST get_legal_changes", "EvidenceUnit.unapplied_changes", "CheckResult.unapplied_changes",
            "AnchorView.unapplied_changes"} <= set(said)  # fmt: skip
    for where, text in said.items():
        assert _plain(CHANGED_PART) in _plain(text), where
        assert _plain(CURRENTNESS_BASIS) in _plain(text), where
    # The wording itself: it covers numbering and a neighbouring part, and asserts no change of words.
    assert "may affect" in CHANGED_PART and "numbering" in CHANGED_PART and "next to it" in CHANGED_PART
    assert "`basis` of `record`" in CURRENTNESS_BASIS and "does not establish" in CURRENTNESS_BASIS
    # The names it uses are the response's own.
    currentness = TypeAdapter(public.Currentness).json_schema()["properties"]
    assert {"state", "basis"} <= set(currentness) and "record" in currentness["basis"]["enum"]


def test_the_instructions_do_not_say_every_recorded_change_changed_the_words():
    """`unapplied_changes` is also given for a renumbering and for a part inserted next to the part read,
    which leave its words as they were (retrieval.qualifications.reaches)."""
    from datetime import date

    from api.mcp import INSTRUCTIONS
    from retrieval.qualifications import Change, reaches

    inserted = Change("e1", "inserted", "provision", (), date(2024, 3, 1), "day", None, ("s. 41A",), "sec_41")
    renumbered = Change("e2", "renumbered", "provision", ("sec_6",), date(2024, 3, 1), "day", None)
    assert reaches(inserted, "sec_41") and reaches(renumbered, "sec_6")
    for text in _said_of_changes().values():
        assert not re.search(r"a later law (?:has )?changed (?:its|the|their|these) words", text)
        assert not re.search(r"unapplied_changes[^.]*\bchanged its words", text)
    # What a client must still do, where words may have changed.
    assert "do not present them as current law" in INSTRUCTIONS
    assert "amending_anchor_id" in INSTRUCTIONS and "get_legal_changes" in INSTRUCTIONS


def test_the_check_is_never_said_to_settle_whether_a_part_applies():
    """With no reviewed event deciding a part, Check cited parts answers from the whole record (`basis`
    `record`): nothing may say that it says whether a part applies, and its own descriptions say what a
    record-level answer is worth."""
    from datetime import date
    from types import SimpleNamespace

    from api.mcp import INSTRUCTIONS
    from api.openapi_docs import CURRENTNESS_BASIS
    from retrieval.legal_time import Event, provision_currentness, record_currentness
    from scripts.docs_reference import documents

    # A section of a law marked current, whose only reviewed event is an insertion after another section.
    today = date(2026, 12, 18)
    record = record_currentness(
        "current", SimpleNamespace(effective_from=None, effective_until=None), None, today
    )
    events = [Event("e1", "inserted", "provision", ("sec_41",), date(2024, 3, 1), None, "day", None, None)]
    answer = provision_currentness(events, None, "sec_5", [], None, today, record=record)
    assert (answer.state, answer.basis) == ("in_force", "record")

    spec = json.loads(documents()["openapi.json"])
    tools = json.loads(documents()["mcp-tools.json"])
    everything = [documents()["openapi.json"], documents()["mcp-tools.json"], INSTRUCTIONS, *CONTENT.values()]
    for text in everything:
        assert not re.search(r"says whether (?:a|the|that|each|this|one) part applies", text)
        assert not re.search(r"says whether it applies", text)
    checks = [next(t for t in tools if t["name"] == "check_currentness")["description"]]
    checks += [
        operation["description"]
        for methods in spec["paths"].values()
        for operation in methods.values()
        if operation["operationId"] == "check_currentness"
    ]
    assert len(checks) == 2
    for description in checks:
        assert "in force on a date" in description
        assert _plain(CURRENTNESS_BASIS) in _plain(description)


def test_the_changelog_keeps_the_corrected_entry_and_says_what_changed():
    """A client that followed the entry of 7 December 2026 finds a newer entry saying it was wrong, and the
    old sentence is still there, marked."""
    from api.openapi_docs import CHANGED_PART, CURRENTNESS_BASIS

    entries = re.split(r"^## ", CONTENT["changelog"], flags=re.M)[1:]
    older = next(e for e in entries if e.startswith("7 December 2026"))
    assert CORRECTED.search(older)
    correction = entries[: entries.index(older)]
    correction = next(e for e in correction if "Correction to the entry of 7 December 2026" in e)
    assert CHANGED_PART in correction and CURRENTNESS_BASIS in correction
    assert "The response format is unchanged" in correction
    # The date in the mark is the correction's own heading.
    assert f"(Corrected on {correction.splitlines()[0]}:" in older


def test_ai_tools_doc_links_and_host_include():
    ai_tools = CONTENT["ai-tools"]
    assert "{{ai-hosts}}" in ai_tools
    known = pages()
    broken = []
    for target in re.findall(r"\]\((/docs[^)\s]*|#[^)\s]+)\)", ai_tools):
        path, _, anchor = target.partition("#")
        slug = "ai-tools" if not path else path.removeprefix("/docs").strip("/")
        if slug not in known:
            broken.append(target)
        elif anchor and known[slug] is not None and anchor not in known[slug]:
            broken.append(f"{target} (no such heading)")
    assert not broken, broken


def test_ai_integration_surfaces_obey_standing_rules():
    targets = [
        WEB / "src" / "connect.tsx",
        WEB / "src" / "ai-hosts.ts",
        DOCS / "content" / "ai-tools.md",
    ]
    plan_scope_re = re.compile(
        r"\b(starter|plan|plans|scope|allowance|limit|limits|tier|jurisdiction)\b", re.I
    )
    for path in targets:
        text = path.read_text()
        without_urls = re.sub(r"https?://\S+", "", text)
        assert not re.search(r"(?<!Open )\bAlvary\b", without_urls), path.name
        assert not re.search(r"\bcommercial\s+Alvary\b", text, re.I), path.name
        assert "metadata-only" not in text.lower(), path.name
        without_doc_routes = re.sub(r"/docs/[\w/-]+", "", text)
        assert not re.search(r"\bbulk[- ]download\b|\bmirror(ing|ed|s)?\b", without_doc_routes, re.I), (
            path.name
        )
        for lineno, line in enumerate(text.splitlines(), start=1):
            if not plan_scope_re.search(line):
                continue
            cleaned = re.sub(r"\bcountry['’]s\s+law\b", "", line, flags=re.I)
            cleaned = re.sub(r"\b(billing|location)\s+country\b", "", cleaned, flags=re.I)
            assert not re.search(r"\bcountry\b", cleaned, re.I), f"{path.name}:{lineno}: {line.strip()}"


def test_receipts_and_nested_fields_distinguish_wording_from_effect():
    from api.store import ROOT
    from scripts.docs_reference import documents

    docs = documents()
    for text in (
        docs["mcp-tools.json"],
        docs["openapi.json"],
        *((ROOT / "web/public/agents" / name).read_text() for name in ("receipt.js", "receipt-card.js")),
    ):
        assert not re.search(
            r"later law changed (the words checked|these words|them)|Whether the part .*?was in force", text
        )


def test_release_check_refuses_either_undated_changelog_entry(tmp_path, monkeypatch):
    from scripts import docs_reference

    data = tmp_path / "data"
    data.mkdir()
    (tmp_path / "content").mkdir()
    monkeypatch.setattr(docs_reference, "DATA", data)
    monkeypatch.setattr(docs_reference, "documents", lambda: {})
    from datetime import datetime

    class Clock:
        @staticmethod
        def now(tz):
            return datetime(2026, 12, 18, tzinfo=tz)

    monkeypatch.setattr(docs_reference, "datetime", Clock)
    page = tmp_path / "content" / "changelog.md"
    for heading, marker, expected in [
        ("18 December 2026", "DATE TO BE SET AT RELEASE", 1),
        ("DATE TO BE SET AT RELEASE", "18 December 2026", 1),
        ("18 December 2026", "19 December 2026", 1),
        ("31 February 2027", "31 February 2027", 1),
        ("1 January 2099", "1 January 2099", 1),
        ("19 December 2026", "19 December 2026", 1),
        ("18 December 2026", "18 December 2026", 0),
    ]:
        page.write_text(
            f"## {heading}\n- Correction to the entry of 7 December 2026\n"
            f"## 7 December 2026\n(Corrected on {marker}: this sentence was wrong. See that entry.)"
        )
        assert docs_reference.main(["--release"]) == expected


def test_public_release_checks_the_exact_build_directory():
    from api.store import ROOT

    deploy = (
        (ROOT / "deployment/gcp/public_service.sh").read_text().split("deploy() {", 1)[1].split("\n}", 1)[0]
    )
    assert (
        deploy.index("git archive HEAD")
        < deploy.index("scripts.docs_reference --release")
        < deploy.index("builds submit")
    )
    assert 'cd "$context"' in deploy


# What only we know: a requirement's code, a plan's phase, a decision's date, a module of ours.
OURS = re.compile(
    r"\b(?!SHA-|UTF-)(?:OA-[A-Z]\d+|[A-Z]{2,5}-\d{2}|M\d{1,2}[a-z]?-\d{2}|D\d{1,2},)|\b[Pp]hase \d|-status plan"
    r"|owner decision|\b(?:api|schema|rights|accounts|operations|workbench|retrieval)\.[a-z]+\b(?!\.)"
)


def described(node, at=""):
    """Every description a reader of the reference, or an AI tool, is given."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("description", "summary") and isinstance(value, str):
                yield at, value
            yield from described(value, f"{at}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from described(value, f"{at}/{index}")


@pytest.mark.parametrize("served", [SPEC, TOOLS], ids=["REST", "MCP"])
def test_no_description_carries_our_own_labels(served):
    texts = list(described(served))
    assert len(texts) > 100
    addresses = re.compile(r"https?://\S+|\]\([^)]+\)")
    found = {(at, m.group()) for at, text in texts for m in OURS.finditer(addresses.sub("", text))}
    assert not found, sorted(found)


def test_our_labels_are_known_when_seen():
    for label in (
        "(JUR-04, DAT-03)",
        "(legal-status plan, Phase 2B)",
        "(M11b-02)",
        "(D2, 2026-12-06)",
        "(api.applicable)",
    ):
        assert OURS.search(label), label
    for fine in ("SHA-256 in UTF-8", "oa-receipt-2", "2026-01-01", "RFC 9457", "s. 41A"):
        assert not OURS.search(fine), fine
