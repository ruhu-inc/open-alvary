"""A document's text as the public page would be sent it, before anything is published (E4).

The preview draws this with the public site's own reader. The answer is built and measured by the code
that answers the public page (api.reader, api.site), so a text the page would refuse as too large is
refused here in the same way. It goes to a signed-in operator only: nothing is stored, cached, counted
or indexed."""

from datetime import UTC, datetime

from api import catalogue, reader, site
from operations.publish import structure_rows
from schema.models import SourceVersion


def shown(act: dict, provenance: dict, view: dict, built) -> dict:
    """`built` (a workbench.publication text, saved or proposed) as the reader would open it."""
    official = provenance.get("url") or act.get("url") or ""
    out = {
        "title": view["values"].get("identity.title") or act["title"],
        "official": official,
        "structure_sha256": built.structure_sha256,
        "errors": len(built.errors),
        # Lines of the printed contents that no part answers: the reader would open nothing for them.
        "unopened": [
            node["heading"] or node["label"] or node["locator"]
            for node in built.structure.canonical()
            if node["kind"] == "contents_entry" and not node.get("target")
        ],
        "answer": None,
    }
    text = built.serialized.text
    if not text.strip():
        return out | {"state": "none"}
    retrieved = provenance.get("retrieved_at")
    # Not validated as a published version is: a draft may still lack its address or retrieval date.
    version = SourceVersion.model_construct(
        id=f"preview-{act['id']}",
        source_id=act["id"],
        retrieved_at=datetime.fromisoformat(retrieved) if retrieved else datetime.now(UTC),
        content_hash=built.text_sha256,
        canonical_text=text,
        language=act.get("language") or "en",
    )
    nodes = structure_rows(act["id"], version.id, built)
    answer = reader.answer(version, nodes, [version], None, None)
    if len(nodes) > catalogue.MAX_STRUCTURE_ROWS or len(site.text_payload(answer)) > site.MAX_TEXT_BYTES:
        return out | {"state": "too-large"}
    return out | {"state": "ready", "answer": answer}
