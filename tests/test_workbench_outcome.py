"""E4 and P6.2: approval, public version, last run, next action and who does it, each told apart."""

import json
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest
from test_structure_editing import ready
from test_workbench import ACT, save, signed_in
from test_workbench import world as world  # noqa: F401

from workbench import outcome
from workbench.store import publication_status

HASH = "a" * 64


def status(**more):
    return {
        "details": "public",
        "text": "public",
        "reason": "",
        "run_id": 7,
        "updated_at": "2026-12-01T01:40:00+00:00",
        "publication_evidence": {"record": {"revision": 2}, "versions": {"ver_1": {"revision": 2}}},
        **more,
    }


def facts(state, *, decision="approved", revision=2, approved=True, was=None, is_ready=True, **more):
    head = {"decision": decision, "revision": revision, "created_at": "2026-11-30T10:00:00+00:00"}
    return outcome.facts(state, head=head, approved=approved, status=was, ready=is_ready, **more)


def test_an_unsigned_edit_waits_for_approval_beside_the_version_still_public():
    now = facts("public_edited", approved=False, was=status())
    assert now["approval"]["words"] == "Correction awaiting approval"
    assert now["public"]["words"] == "Details and text (approval 2)" and now["public"]["text"] == 2
    assert now["last_run"]["run"] == 7
    assert now["next"] == {"words": "Approve the correction", "role": "Approver"}
    assert facts("public_edited", approved=False, was=status(), is_ready=False)["next"]["role"] == "Reviewer"


def test_a_failed_replacement_names_what_is_still_public_and_who_acts():
    now = facts("blocked", revision=3, was=status(reason="the record does not build"))
    assert now["approval"]["revision"] == 3 and now["public"]["record"] == 2
    assert now["last_run"]["words"] == "the record does not build" and now["next"]["role"] == "Reviewer"
    assert facts("blocked", undecided=True)["next"]["role"] == "Owner"
    assert facts("blocked", problem="Add the link.")["next"]["words"] == "Add the link."
    # Ready for approval, and the run would skip it: the reviewer's next step is said, not only the approval.
    ready = facts("not_reviewed", decision=None, approved=False, problem="Add the link.")["next"]
    assert ready["words"].startswith("Add the link. Until then") and ready["role"] == "Reviewer"


@pytest.mark.parametrize(
    "was, words",
    [
        (None, "Never published"),
        (status(publication_evidence=None), "Public state unconfirmed"),
        (status(details="taken_down", text="withdrawn"), "Unavailable"),
        (status(text="withdrawn"), "Text unavailable"),
        (status(details="blocked", text="blocked"), "Not public"),
    ],
)
def test_nothing_is_called_public_that_no_run_confirmed(was, words):
    assert words in facts("next_run", was=was)["public"]["words"]


WORDS = "1. A person may apply."
SENT = sha256(WORDS.encode()).hexdigest()


def text(version="ver_1", content=SENT, words=WORDS):
    said = {"id": version, "content_hash": content, "language": "en"}
    listed = [{"id": "ver_0", "language": "fr"}, {"id": version, "language": "en"}]
    return 200, {"schema": "reader-1", "text": said, "texts": listed, "nodes": [], "canonical_text": words}


def altered(**changed):
    return 200, {name: value for name, value in {**text()[1], **changed}.items() if value is not None}


@pytest.mark.parametrize(
    "answer, state",
    [
        (text(), "served"),
        (text(content="b" * 64), "unconfirmed"),  # another text than the one approved
        (text(version="ver_2"), "unconfirmed"),
        ((410, {}), "gone"),
        ((503, {}), "unconfirmed"),
        # F13, KT-AP-07: well-made JSON of another shape is no text, and no error here.
        ((200, {}), "unconfirmed"),
        ((200, {"text": "unavailable"}), "unconfirmed"),
        ((200, {"text": ["unavailable"]}), "unconfirmed"),
        ((200, {**text()[1], "nodes": 5}), "unconfirmed"),
        ((200, {**text()[1], "nodes": ["x"]}), "unconfirmed"),
        ((200, {**text()[1], "text": {**text()[1]["text"], "language": 5}}), "unconfirmed"),
        # V16: no words, or other words than the ones whose hash it gives. V17: a part named by a list.
        (text(words=""), "unconfirmed"),
        (text(words="A different reading entirely."), "unconfirmed"),
        ((200, {k: v for k, v in text()[1].items() if k != "canonical_text"}), "unconfirmed"),
        ((200, {**text()[1], "text": {"id": "ver_1", "content_hash": SENT}}), "unconfirmed"),
        ((200, {**text()[1], "nodes": [{"locator": ["art_2"]}]}), "unconfirmed"),
        ((200, {**text()[1], "nodes": [{"kind": 5}]}), "unconfirmed"),
        # D10: an answer the record page itself would not show.
        (altered(schema="reader-2"), "unconfirmed"),
        (altered(schema=None), "unconfirmed"),
        (altered(texts=None), "unconfirmed"),
        (altered(texts=[]), "unconfirmed"),
        (altered(texts=[{"id": "ver_0"}]), "unconfirmed"),
        (altered(texts=["ver_1"]), "unconfirmed"),
        (altered(text={**text()[1]["text"], "language": None}), "unconfirmed"),
        (altered(text={**text()[1]["text"], "language": 0}), "unconfirmed"),
        (altered(text={**text()[1]["text"], "language": ""}), "unconfirmed"),
        (OSError("down"), "unconfirmed"),
        (ValueError("not JSON"), "unconfirmed"),
    ],
)
def test_only_the_public_site_itself_confirms_what_readers_are_sent(monkeypatch, answer, state):
    monkeypatch.setenv(outcome.SITE, "https://public.example/")
    asked = []

    def get(url):
        asked.append(url)
        if isinstance(answer, Exception):
            raise answer
        return answer

    said = outcome.served("a/b", status(), {2: SENT}, get)
    assert said["state"] == state
    assert asked == ["https://public.example/site/v1/sources/a%2Fb/text?version=ver_1"]


def test_the_details_are_confirmed_only_by_an_answer_that_names_the_record(monkeypatch):
    """KT-AP-02, F11."""
    monkeypatch.setenv(outcome.SITE, "https://public.example")
    was = status(text="withdrawn")
    for body, state in (({"id": "a"}, "details"), ({"id": "b"}, "unconfirmed"), ({}, "unconfirmed")):
        assert outcome.served("a", was, {2: HASH}, lambda _, body=body: (200, body))["state"] == state


@pytest.mark.parametrize("sent", ["redirect", "list", "cut short", "not http"])
def test_an_answer_that_is_not_the_sites_own_is_unconfirmed_and_never_an_error(monkeypatch, sent):
    """KR-AP-05: another address's answer is not the site's, and a broken one is no fault of the workbench."""
    body = json.dumps(text()[1]).encode()

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):
            if sent == "not http":
                return self.wfile.write(b"nonsense\r\n\r\n")
            if sent == "redirect" and self.path != "/elsewhere":
                self.send_response(302)
                self.send_header("Location", "/elsewhere")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            said = b"[]" if sent == "list" else body
            self.send_response(200)
            self.send_header("Content-Length", str(len(said) + (9 if sent == "cut short" else 0)))
            self.end_headers()
            self.wfile.write(said[:-3] if sent == "cut short" else said)

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Site)
    Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv(outcome.SITE, f"http://127.0.0.1:{server.server_port}")
    try:
        assert outcome.served("a", status(), {2: SENT})["state"] == "unconfirmed"
    finally:
        server.shutdown()
        server.server_close()


def test_a_workbench_that_cannot_ask_says_unconfirmed(world, monkeypatch):
    monkeypatch.delenv(outcome.SITE, raising=False)
    answer = signed_in(world, "reviewer@example.org").get(f"/api/documents/{ACT}/public-state").json()
    assert answer["state"] == "unconfirmed" and answer["why"]


def test_the_document_the_lists_and_the_publishing_page_say_the_same(world, monkeypatch):
    editor, signer = ready(world, monkeypatch)
    kept = {k: v for k, v in status().items() if k != "updated_at"}
    from datetime import UTC, datetime

    # Public under the first approval; then a page is changed, so a correction waits.
    kept["publication_evidence"]["record"] |= {"revision": 1, "at": datetime.now(UTC).isoformat()}
    kept["publication_evidence"]["versions"]["ver_1"] |= {"revision": 1}
    with world[0].engine.begin() as db:
        db.execute(
            publication_status.insert().values(
                document_id=ACT, work=ACT, jurisdiction="ng", updated_at=datetime.now(UTC), **kept
            )
        )
    assert save(
        editor, page=2, expected=1, units=[{"kind": "paragraph", "text": "2. Changed."}], status="attention"
    ).is_success
    page = signer.get(f"/api/documents/{ACT}").json()["publication"]
    assert page["outcome"]["approval"]["state"] == "correction_waits" and page["state"] == "public_edited"
    listed = {d["id"]: d for d in signer.get("/api/documents").json()["documents"]}[ACT]
    queued = next(t for t in signer.get("/api/queue").json()["tasks"] if t["id"] == ACT)
    published = [
        d for c in signer.get("/api/publishing").json()["countries"] for d in c["documents"] if d["id"] == ACT
    ]
    assert listed["outcome"] == queued["outcome"] == page["outcome"] == published[0]["outcome"]
    assert listed["publication"] == queued["publication"] == page["state"]
