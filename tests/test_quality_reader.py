import pytest
from fastapi.testclient import TestClient

from demo.quality.reader import Access, application


@pytest.mark.parametrize(
    "day,lang,words,warning",
    [
        ("06-30", "en", "3. A permit lasts one year.", "future"),
        ("06-30", "fr", "3. Un permis est valable un an.", "future"),
        ("08-01", "en", "3. A permit lasts one year.", "No consolidated wording"),
        ("08-01", "fr", "3. Un permis est valable un an.", "translation was unavailable"),
        ("11-01", "en", "8. A permit lasts two years.", "renumbering"),
        ("11-01", "fr", "3. Un permis est valable un an.", "No consolidation in this language"),
    ],
)
def test_dated_sources_and_recheck_before_copy(day, lang, words, warning):
    access = Access()
    q = {"language": lang, "day": "2025-" + day}
    with TestClient(application(access)) as client:
        a = client.post("/read", json=q).json()
        assert a["text"] == words and a["language"] == lang and a["cutoff"] == "2025-11-02"
        assert a == client.post("/machine", json=q).json()["result"]
        q["pin"] = a["pin"]

        def copy():
            return client.post("/copy", params={"comparison": a["comparison"]}, json=q)

        copied = copy().json()["copy"]
        assert copied.splitlines()[0] == words and warning in copied and a["link"] in copied
        assert client.post("/read", json=q | {"language": "fr" if lang == "en" else "en"}).status_code == 409
        access.amendment = False
        access.revision += 1
        assert copy().status_code == 409
        q.pop("pin")
        restricted = client.post("/read", json=q).json()
        assert (
            restricted["copy"].startswith("3.")
            and "Coverage of amendments is incomplete." in restricted["copy"]
        )
        assert "two years" not in str(restricted) and "Amendment A" not in str(restricted)
        access.permitted = False
        assert client.post("/read", json=q).status_code == client.post("/machine", json=q).status_code == 404


def test_exact_pilot_and_outage():
    access = Access()
    with TestClient(application(access)) as c:
        q = {"document": "pilot", "day": "2099-06-30"}

        def read(**extra):
            return c.post("/read", json=q | extra)

        assert read(section=5).status_code == 404
        for day, warning in [("2099-06-30", "Earlier"), ("2099-07-01", "Reviewed stop")]:
            a = read(day=day).json()
            assert a["text"] == "3. This Act commences on 1 July." and warning in a["copy"]
            assert (a["start_byte"], a["end_byte"]) == (101, 133)
            assert "stop" not in read(section=2, day=day).json()["copy"]
            assert "stop" not in read(document="annex", section=1, day=day).json()["copy"]
        access.stored_start = 41
        assert read().status_code == 409
        assert "within section 2" in c.get("/search?country=pilot").json()["status"]
        access.index = False
        assert c.get("/search?country=pilot").status_code == 503
        assert c.get("/search?country=other").status_code == 404
        access.permitted = False
        assert c.get("/search?country=pilot").json() == {"status": "Record only"}
