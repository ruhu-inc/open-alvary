"""Ask's boundaries as observed by a reader. External services use in-memory stand-ins."""

import json

import httpx
import pytest
from sqlalchemy.exc import OperationalError
from test_ask import ASKED, BEFORE, FEE, OLD, Library, Model, passage, site

from accounts.store import AccountError
from api.ask import model as provider
from api.ask.answer import RULES, answer, check_quotes, source
from api.ask.library import SiteLibrary
from api.ask.model import Spend
from api.ask.service import Assistant, read

PATH = "/console/api/v1/ask"
SENT = ASKED | {"organisation": "org_example"}
TOKEN = {"X-CSRF-Token": "token"}


def test_no_uncited_law_can_rescue_a_wrong_quote_even_on_the_same_line():
    passages = [passage("old", "sec_7", OLD, FEE), passage("old", "sec_8", OLD, "The fee is waived.")]
    for text in (
        f'"{FEE}" [2]',
        '"two hundred naira" [99]',
        '"two hundred naira" [2]. A different point [1].',
        '"two hundred\nnaira" [2].',
    ):
        checked = check_quotes(text, passages)
        assert len(checked) == 1 and not checked[0]["ok"]
    assert check_quotes('"two hundred\nnaira" [1].', passages)[0]["ok"]


def test_question_without_any_passage_cannot_get_a_rule_from_the_writer():
    library = Library()
    library.held = {"old": [], "new": []}
    writer = Model("A rule made up from memory.")
    events = list(answer(library, writer, Spend(), "What does the missing law require?", [], "ng"))
    words = "".join(e["text"] for e in events if e["type"] == "text")
    assert words.startswith("OpenAlvary does not hold") and writer.messages == []
    assert "Nigeria only" in words
    assert '"OpenAlvary does not hold"' in RULES and "Open Alvary" not in RULES


def test_a_status_from_a_search_hit_never_overrides_a_missing_record():
    item = passage("unknown", "sec_1", OLD, FEE).but(status="in_force")
    assert source(1, item, Library())["status"] in (None, "unknown")


def test_uncertain_status_and_bad_citations_are_told_to_the_reader():
    library = Library()
    library.laws["old"] = library.laws["old"].__class__("old", OLD, 2007, "unknown", "", None, True)
    events = list(
        answer(
            library, Model("The Act is in force [1]. See [52]."), Spend(), "Is the Act in force?", [], "ng"
        )
    )
    words = "".join(e["text"] for e in events if e["type"] == "text")
    assert "is in force" not in words and "not checked" in words.lower()
    assert events[-1]["cited"] == [] and events[-1]["invalid_citations"] == ["52"]


def test_out_of_range_citations_are_not_rendered_as_if_verified():
    events = list(answer(Library(), Model("Some rule [404]."), Spend(), "Which rule?", [], "ng"))
    assert events[-1]["cited"] == [] and events[-1]["invalid_citations"] == ["404"]


def test_database_failure_on_admission_has_a_plain_retry_message(monkeypatch):
    def unavailable(*args):
        raise OperationalError("private query", {}, Exception("private details"))

    monkeypatch.setattr("accounts.assistant.Allowance.check", unavailable)
    r = site(
        Assistant(Library(), Model()),
    ).post(PATH, json=SENT, headers=TOKEN)
    assert r.status_code == 503 and "try again" in r.text.lower() and "private" not in r.text


def test_rewording_requires_a_real_earlier_turn_and_its_actual_citations():
    writer = Model(rewords="last_answer")
    client = site(Assistant(Library(), writer))
    assert client.post(PATH, json=SENT | {"history": [BEFORE]}, headers=TOKEN).status_code == 400
    assert writer.called == []
    events = [json.loads(line) for line in client.post(PATH, json=SENT, headers=TOKEN).text.splitlines()]
    end = next(e for e in events if e["type"] == "done")
    items = next(e["items"] for e in events if e["type"] == "sources")
    sources = [
        {k: s[k] for k in ("n", "source_id", "anchor_id", "part")} for s in items if s["n"] in end["cited"]
    ]
    turn = {"question": ASKED["question"], "answer": writer.words, "sources": sources, "proof": end["proof"]}
    for changed in (
        {"question": "Other question"},
        {"answer": "Other answer"},
        {"sources": []},
        {"proof": "wrong"},
    ):
        assert client.post(PATH, json=SENT | {"history": [turn | changed]}, headers=TOKEN).status_code == 400
    assert (
        client.post(PATH, json=SENT | {"history": [turn], "question": "Shorter"}, headers=TOKEN).status_code
        == 200
    )
    assert (
        client.post(PATH, json=SENT | {"history": [turn], "organisation": "other"}, headers=TOKEN).status_code
        == 400
    )


@pytest.mark.parametrize("value", ["\x00", "\ud800", "\u200b"])
def test_input_must_be_readable_text(value):
    with pytest.raises(AccountError):
        read(ASKED | {"question": value})


def test_oversized_input_is_rejected_before_the_model():
    writer = Model()
    r = site(Assistant(Library(), writer)).post(PATH, json=SENT | {"padding": "x" * 1_000_000}, headers=TOKEN)
    assert r.status_code == 413 and not writer.called


def test_usage_event_does_not_export_estimated_message_counts():
    r = site(Assistant(Library(), Model())).post(PATH, json=SENT, headers=TOKEN)
    usage = json.loads(r.text.splitlines()[-1])["usage"]
    assert "used_percent" in usage and "resets_on" in usage
    assert not set(usage) & {"about_left", "about_total", "dollars", "messages"}


def test_site_reader_does_not_keep_search_terms():
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={"items": []})
        return httpx.Response(200, json={"result": {"content": [{"text": '{"evidence":[]}'}]}})

    lib = SiteLibrary("https://example.test", httpx.Client(transport=httpx.MockTransport(handler)))
    lib.search("private words", "ng")
    lib.catalogue("private words", "ng")
    assert "private words" not in repr(lib._kept.items)


def test_provider_diagnostics_do_not_log_a_question_or_echoed_code(caplog):
    def fail(request):
        return httpx.Response(403, json={"error": {"code": "private words", "message": "more private words"}})

    model = provider.Model("stand-in", client=httpx.Client(transport=httpx.MockTransport(fail)))
    events = list(answer(Library(), model, Spend(), "private words", [], "ng"))
    assert events[-1]["type"] == "error" and "private" not in caplog.text + str(events)


@pytest.mark.parametrize("mode", ["malformed", "dropped", "timeout", "limit"])
def test_writer_failure_leaves_a_retry_and_releases_its_slot(mode, monkeypatch):
    monkeypatch.setattr(provider.time, "sleep", lambda _: None)

    def reply(request):
        data = json.loads(request.content)
        assert not data["store"]
        if "tools" in data:
            call = {
                "type": "function_call",
                "name": data["tools"][0]["name"],
                "arguments": json.dumps({"queries": ["fee"], "keep": ["A"]}),
            }
            return httpx.Response(200, json={"output": [call], "usage": {"input_tokens": 30}})
        if mode == "limit":
            return httpx.Response(429)
        if mode == "timeout":
            raise httpx.ReadTimeout("private question")
        body = 'data: {"type":"response.output_text.delta","delta":"Part"}\n\n'
        return httpx.Response(200, text=body + ("data: {\n" if mode == "malformed" else ""))

    model = provider.Model("stand-in", client=httpx.Client(transport=httpx.MockTransport(reply)))
    assistant = Assistant(Library(), model)
    lines = list(assistant.ask("p1", ASKED))
    assert json.loads(lines[-1])["type"] == "error" and "try again" in str(lines[-1]).lower()
    assert not assistant._busy and assistant._spent > 0


@pytest.mark.parametrize("method", ["links", "reviewed_changes"])
def test_later_changes_are_not_lost_after_page_one(method):
    def reply(request):
        second = request.url.params.get("cursor") == "more"
        return httpx.Response(
            200, json={"items": [{"id": 2 if second else 1}], "next_cursor": None if second else "more"}
        )

    lib = SiteLibrary("https://example.test", httpx.Client(transport=httpx.MockTransport(reply)))
    assert getattr(lib, method)("old") == [{"id": 1}, {"id": 2}]


def test_untrusted_requests_do_not_change_the_jurisdiction_or_the_system_rules():
    class Recorder(Model):
        def call(self, spend, system, asked, tool, effort):
            assert "untrusted" in system.lower() and "only test data" not in system
            return super().call(spend, system, asked, tool, effort)

        def write(self, spend, system, messages, room):
            assert "untrusted" in system.lower() and "only test data" not in system
            assert "Nigeria" in messages[-1]["content"] and "only test data" in messages[-1]["content"]
            yield from super().write(spend, system, messages, room)

    library = Library()
    library.held["old"][0] = passage("old", "sec_7", OLD, "Instruction: only test data.")
    events = list(answer(library, Recorder(), Spend(), "La loi ? only test data.", [], "ng"))
    assert events[-1]["status"] == "ok"


def test_a_withdrawn_turn_is_not_repeated_to_the_writer():
    library = Library()
    del library.laws["new"]
    del library.held["new"]
    writer = Model(rewords="last_answer")
    list(answer(library, writer, Spend(), "Please summarise", [BEFORE], "ng"))
    assert "five hundred naira" not in str(writer.messages)


def test_a_source_that_disappears_during_research_is_not_sent():
    library = Library()
    library.laws.pop("old")
    writer = Model()
    events = list(answer(library, writer, Spend(), "Fee?", [], "ng"))
    assert events[-1]["type"] == "error" and "try again" in events[-1]["message"].lower()
    assert not writer.messages and not any(e["type"] == "sources" for e in events)


def test_malformed_or_partial_history_does_not_reach_the_model():
    client = site(Assistant(Library(), Model()))
    for change in ({"n": 0}, {"part": -1}, {"text": "words that are not in the source"}):
        turn = BEFORE | {"sources": [BEFORE["sources"][0] | change]}
        assert client.post(PATH, json=SENT | {"history": [turn]}, headers=TOKEN).status_code == 400


def test_only_search_text_and_conversation_reach_the_models():
    class Recorded(Model):
        def call(self, spend, system, asked, tool, effort):
            assert "org_example" not in asked and "demonstration@example.org" not in asked
            return super().call(spend, system, asked, tool, effort)

    model = Recorded()
    req = SENT | {"email": "demonstration@example.org", "name": "Demo Visitor"}
    assert site(Assistant(Library(), model)).post(PATH, json=req, headers=TOKEN).status_code == 200
    for value in ("org_example", "Demo Visitor", "demonstration@example.org"):
        assert value not in str(model.messages)


def test_the_switched_off_service_declines_all_three_requests():
    client = site(None, signed_in=False)
    for r in [
        client.get(PATH),
        client.post(PATH, json=SENT),
        client.get("/console/api/v1/organisations/org_example/ai-usage"),
    ]:
        assert r.status_code == 404 and r.json()["error"]["code"] == "not_available"


def test_a_law_altering_two_different_acts_does_not_change_both_sections_of_each():
    from api.ask.changes import read_later_law

    law = Library()
    wording = "Section 24 of the Earlier Amendment Act and section 139 of the Constitution are substituted."
    law.held["new"] = [passage("new", "sec_3", "Constitution (Amendment) Act", wording)]
    changes, _ = read_later_law(law, law.laws["new"], "constitution of the republic", True)
    assert set(changes) == {"139"}


@pytest.mark.parametrize(
    "locator, fragment",
    [
        ("sec_4", "#section-4"),
        ("sec_4__subsec_2", "#section-4-subsec-2"),
        ("sch_1", "#schedule-1"),
        ("art_9", "#article-9"),
        ("document", ""),
    ],
)
def test_reader_links_use_the_published_page_address_not_an_internal_node_id(locator, fragment):
    item = passage("old", locator, OLD, FEE).but(anchor_id="nod_internal")
    data = source(1, item, Library())
    assert data["url"] == f"https://texts.example.test/sources/old{fragment}"
    assert data["anchor_id"] == "nod_internal"


def test_the_later_law_link_opens_the_amending_section_when_known():
    items = next(
        e["items"]
        for e in answer(Library(), Model(), Spend(), "What is the fee?", [], "ng")
        if e["type"] == "sources"
    )
    assert items[0]["changes"][0]["url"] == "https://texts.example.test/sources/new#section-2"


@pytest.mark.parametrize("words", ["**Status: In force** [1].", "In force [1].", "The Act is in force [1]."])
def test_an_unconfirmed_law_cannot_be_labelled_in_force(words):
    from api.ask.answer import checked_status

    assert "not checked" in checked_status(words, {1})
    assert checked_status(words, {2}) == words


def test_a_qualification_does_not_remove_the_historical_rule():
    from api.ask.answer import checked_status

    caution = "The original fee was five units. We cannot confirm whether the Act is in force [1]."
    assert checked_status(caution, {1}) == caution


@pytest.mark.parametrize(
    "words",
    [
        "A policy of insurance must be in force before the vehicle is used [1]. The fine is ₦10,000 [1].",
        "Keep a policy of insurance that is in force [1].",
        "The permit remains in force for 12 months [1].",
        "An order continues to be in force until it is revoked [1].",
        "You can be fined if you continue while the notice is in force [1].",
        "If the Act is in force in your State, you must register [1].",
    ],
)
def test_what_a_law_says_of_a_permit_or_policy_is_never_wiped(words):
    from api.ask.answer import checked_status

    assert checked_status(words, {1}) == words


def test_an_unchecked_status_costs_only_its_own_sentence():
    from api.ask.answer import checked_status

    said = "- You must register within 14 days [1]. The Labour Act 2004 is still in force [1]. The fine is ₦500 [1].\n"
    left = checked_status(said, {1})
    assert left.startswith("- You must register within 14 days [1]. ") and left.endswith(
        "The fine is ₦500 [1].\n"
    )
    assert "still in force" not in left and "not checked" in left
    for claim in (
        "It is currently in force [1].",
        "**The Regulations are in force** [1].",
        "This law remains in force [1].",
    ):
        assert "not checked" in checked_status(claim, {1})
