"""E4: a text before publishing, as the public page's reader would be sent it."""

from test_structure_editing import ACT, PATH, ready
from test_workbench import world as world  # noqa: F401

from api import reader
from workbench.store import structure_revision

URL = f"/api/documents/{ACT}/reading"


def test_the_saved_text_is_the_answer_the_public_page_reads(world, monkeypatch):
    _, signer = ready(world, monkeypatch)
    answer = signer.get(URL)
    assert answer.is_success, answer.text
    assert answer.headers["Cache-Control"] == "no-store"
    shown, canonical = answer.json(), signer.get(f"/api/documents/{ACT}/canonical").json()
    assert shown["state"] == "ready" and shown["structure_sha256"] == canonical["structure_sha256"]
    assert shown["answer"]["schema"] == "reader-1"
    assert shown["answer"]["canonical_text"] == canonical["text"]
    assert shown["answer"]["nodes"]


def test_the_correction_in_hand_is_shown_and_nothing_is_saved(world, monkeypatch):
    editor, _ = ready(world, monkeypatch)
    data = editor.get(PATH).json()
    at = data["current"]["text"].encode().index(b"3. This Act")
    body = {"base": data["base"], "operations": [{"start_section": at}]}
    answer = editor.post(PATH + "/reading", json=body)
    assert answer.is_success, answer.text
    starts = {n["start_byte"] for n in answer.json()["answer"]["nodes"] if n["kind"] == "section"}
    before = {n["start_byte"] for n in editor.get(URL).json()["answer"]["nodes"] if n["kind"] == "section"}
    assert starts - before == {at}
    with world[0].engine.connect() as db:
        assert db.execute(structure_revision.select()).first() is None
    assert editor.post(PATH + "/reading", json=body | {"base": "0" * 64}).status_code == 409
    assert editor.post(PATH + "/reading", json=body | {"reason": "x"}).status_code == 422
    assert (
        editor.post(PATH + "/reading", json=body | {"operations": [{"start_section": -4}]}).status_code == 422
    )


def test_a_text_the_public_page_refuses_is_refused_here_by_the_same_measure(world, monkeypatch):
    _, signer = ready(world, monkeypatch)
    monkeypatch.setattr(reader, "MAX_TEXT_BYTES", 10)
    shown = signer.get(URL).json()
    assert shown["state"] == "too-large" and shown["answer"] is None and shown["official"]


def test_only_a_signed_in_operator_reads_it(world):
    from test_workbench import client

    assert client(world).get(URL).status_code == 401
