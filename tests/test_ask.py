"""The assistant (/ask): later changes found by rule, quotations checked, and who may ask. No network and no
model: the library and the model here are stand-ins."""

import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect

from accounts.store import AccountError
from api.ask import library as texts
from api.ask import model as provider
from api.ask import research
from api.ask.answer import _held, answer, check_quotes, shown, source
from api.ask.changes import Checker, changed_by, name_of, names, numbers
from api.ask.library import Law, LibraryError, Passage, SiteLibrary
from api.ask.model import Spend
from api.ask.service import MAX_QUESTION, Assistant, read
from api.console import RETURN, AnswerStream, create_console_app

OLD = "National Widgets Agency (Establishment) Act 2007"
NEW = "National Widgets Agency (Establishment) (Amendment) Act 2018"
FEE = "A person who imports a widget shall pay a fee of two hundred naira for each widget imported."


def passage(source, locator, title, text, heading=""):
    return Passage(f"{source}:{locator}", source, locator, title, f"{title}, {locator}", heading, text)


class Library(texts.Library):
    """One Act and one later Act that amends its section 7, linked by nothing but its name."""

    base = "https://texts.example.test"

    def __init__(self, reviewed=(), links=(), fail=None):
        self.reviewed, self.linked, self.fail = list(reviewed), list(links), fail
        self.laws = {
            "old": Law("old", OLD, 2007, "in_force", "", "https://gazette.example.test/old.pdf", True),
            "new": Law("new", NEW, 2018, None, "", None, True),
        }
        self.held = {
            "old": [passage("old", "sec_7", OLD, FEE, "Fees"), passage("old", "sec_8", OLD, "The Agency may sue.")],
            "new": [
                passage("new", "sec_1", NEW, "1. The National Widgets Agency (Establishment) Act is amended as set out in this Act."),
                passage("new", "sec_2", NEW, "2. Section 7 of the Principal Act is amended by substituting “five hundred” for “two hundred”."),
            ],
        }  # fmt: skip

    def _ok(self):
        if self.fail:
            raise LibraryError(self.fail)

    def search(self, query, jurisdiction):
        self._ok()
        return self.held["old"][:1]

    def catalogue(self, query, jurisdiction):
        self._ok()
        return list(self.laws.values())

    def law(self, source_id):
        return self.laws.get(source_id)

    def sections(self, source_id):
        return self.held.get(source_id, [])

    def reviewed_changes(self, source_id):
        self._ok()
        return self.reviewed if source_id == "old" else []

    def links(self, source_id):
        return self.linked if source_id == "old" else []


class Model:
    def __init__(self, words='The fee is "five hundred" naira [2].', cost=0.25, rewords="no", end="ok"):
        self.words, self.cost, self.asked = words, cost, None
        self.rewords, self.end, self.messages, self.called = rewords, end, [], []

    def call(self, spend, system, asked, tool, effort="low"):
        self.called.append(tool["name"])
        if tool["name"] == "searches":
            return {"queries": ["widget import fee"], "rewords": self.rewords}
        return {"keep": ["A"], "add": [], "search_again": []}

    def write(self, spend, system, messages, room):
        self.asked, self.messages = messages[-1]["content"], messages
        spend.dollars += self.cost
        yield "text", self.words
        yield "end", self.end


# ---------- which sections a later law changes ----------
@pytest.mark.parametrize(
    "words, changed",
    [
        ("2. Section 7 of the Principal Act is amended by inserting a new subsection (3).", {"7"}),
        ("3. Sections 5 to 8 and 12 of the Principal Act are repealed.", {"5", "6", "7", "8", "12"}),
        ("Amendment of sections 25(2), (3) and 29(3)", {"25", "29"}),
        ("Substitution of section 31A", {"31a"}),
        # Its own number, a section it only mentions and the words it gives the other law change nothing.
        ("Article 2: Withholding tax is paid monthly.", set()),
        ("An offence under section 9 is tried by the High Court.", set()),
        ("Section 4 of the Principal Act is amended by adding “subject to the repeal of section 90”.", {"4"}),
    ],
)
def test_the_sections_a_later_law_changes_are_read_from_its_own_words(words, changed):
    assert changed_by(words) == changed


def test_a_range_of_sections_is_counted_out():
    assert numbers("5 to 8, 25(2), (3) and 29A") == ["5", "6", "7", "8", "25", "29a"]


def test_a_law_is_not_confused_with_one_whose_name_ends_the_same_way():
    name = name_of("Companies Act 2020")
    assert names("An Act to amend the Companies Act 2020", name)
    assert not names("Section 3 of the Insurance Companies Act is repealed", name)
    assert not names("anything at all", "")


def check(library, *passages):
    with ThreadPoolExecutor(4) as pool, ThreadPoolExecutor(4) as inner:
        return Checker(library, "ng", pool, inner).check(list(passages))


def test_an_amending_act_nobody_linked_is_still_found_and_only_for_the_section_it_changes():
    library = Library()
    (fee, sue), later = check(library, *library.held["old"])
    assert [(c.effect, c.by_title, c.found) for c in fee.changes] == [("Amended", NEW, "read")]
    assert sue.changes == () and sue.changes_note == ""
    assert [p.anchor_id for p in later] == ["new:sec_2"]  # its own words come along, to be cited


def test_a_reviewers_record_stands_in_place_of_what_the_check_read_in_the_same_law():
    recorded = {
        "effect": "words_amended", "amending_citation": "Act 26 of 2018", "amending_work_id": "new",
        "amending_provision": "Act 26 of 2018, s. 2", "affected_locators": ["sec_7"], "effective_from": "2018-11-06",
        "texts": [{"language": "en", "in_this_text": "no"}],
    }  # fmt: skip
    (fee, _), later = check(Library(reviewed=[recorded]), *Library().held["old"])
    assert [(c.found, c.in_text, c.when) for c in fee.changes] == [("reviewed", "no", "2018-11-06")]


RECORDED = {
    "event_id": "evt_00000000-0000-4000-8000-000000000001", "effect": "substituted", "affected": "s. 7",
    "amending_citation": "Widgets (Amendment) Act 2021", "amending_provision": "s. 3", "affected_locators": ["sec_7"],
    "effective_from": "2021-02-01", "texts": [{"language": "en", "in_this_text": "no"}],
    "amending_words": "7. The fee is nine hundred naira.", "evidence_url": "https://nass.example/act.pdf",
}  # fmt: skip


def test_the_recorded_words_of_an_amending_law_that_is_not_held_come_along_to_be_cited():
    library = Library(reviewed=[RECORDED])
    (fee, sue), later = check(library, *library.held["old"])
    words = next(p for p in later if p.recorded)
    assert (
        words.text == "7. The fee is nine hundred naira."
        and words.citation == "Widgets (Amendment) Act 2021, s. 3"
    )
    assert any(c.passage == words for c in fee.changes) and not any(c.passage == words for c in sue.changes)
    told = shown([fee, words], {words.source_id: "In force."})
    assert "Replaced by s. 3 (passage [2]). The words below do not include it." in told
    # The status of the law it changes is not the status of the amending law, and its page is not a record here.
    card = source(2, words, library)
    assert (
        card["status"] is None
        and card["status_note"] == ""
        and card["official_url"] == "https://nass.example/act.pdf"
    )
    assert card["url"].endswith("/sources/old#law-changes") and "was not checked" in card["changes_note"]
    assert check_quotes('It says "The fee is nine hundred naira" [2].', [fee, words])[0]["ok"]


def test_recorded_words_are_read_again_for_a_follow_up_and_dropped_once_corrected():
    cited = [{"sources": [{"n": 2, "source_id": "old", "anchor_id": RECORDED["event_id"], "part": 0}]}]
    assert [p.text for p in _held(Library(reviewed=[RECORDED]), cited)] == [RECORDED["amending_words"]]
    assert _held(Library(reviewed=[RECORDED | {"superseded_by": "evt_x"}]), cited) == []


def test_a_section_inserted_by_a_later_law_is_among_the_sections_ask_may_choose():
    inserted = RECORDED | {"effect": "inserted", "affected": "s. 7", "inserted": ["s. 7A"], "insert_after": "sec_7",
                           "affected_locators": [], "amending_words": "7A. Drones are widgets."}  # fmt: skip
    library = Library(reviewed=[inserted, RECORDED | {"superseded_by": "evt_x"}])
    chosen = [p for p in library.parts("old") if p.recorded]
    assert [(p.heading, p.text) for p in chosen] == [("s. 7A: added", "7A. Drones are widgets.")]
    assert check(library, *chosen)[0] == chosen  # its own words stay as they are, not marked as changed


def test_amending_words_too_long_for_one_passage_are_all_given():
    long = RECORDED | {"amending_words": "\n".join(f"({n}) " + "word " * 150 for n in range(1, 21))}
    library = Library(reviewed=[long])
    _, later = check(library, *library.held["old"])
    said = [p for p in later if p.recorded]
    assert len(said) > 1 and "(20)" in said[-1].text and len({p.key for p in said}) == len(said)


def test_a_check_that_could_not_be_finished_says_so():
    (fee, _), _ = check(Library(fail="busy"), *Library().held["old"])
    assert "could not be finished" in fee.changes_note


def test_a_later_law_that_is_not_held_is_named():
    (fee, _), _ = check(Library(links=[{"kind": "repealed_by", "source_id": "gone", "title": "Widgets Act 2024"}]),
                        *Library().held["old"])  # fmt: skip
    assert "Widgets Act 2024" in fee.changes_note


def test_an_amendment_is_of_the_act_in_force_when_it_was_made():
    library = Library()
    title = "National Widgets Agency (Establishment) Act 2015"
    library.laws["next"] = Law("next", title, 2015, None, "", None, True)
    (fee, _), later = check(library, *library.held["old"])
    assert fee.changes == () and later == []
    assert fee.changes_note == f"A newer law has the same name: {title}."


# ---------- the answer ----------
@pytest.mark.parametrize(
    "said, ok",
    [
        ('The Act says "shall pay a fee of two hundred naira for each widget imported" [1].', True),
        ('The Act says "shall pay a fee of nine hundred naira for each widget imported" [1].', False),
        # Short ones too: a wrong amount is a few words long.
        ('The fee is "two hundred naira" [1].', True),
        ("The fee is “two  hundred naira.” [1]", True),
        ('The fee is "nine hundred naira" [1].', False),
        ('The fee is "hundred nair" [1].', False),
        ('A person who "imports a widget ... shall pay a fee" [1].', True),
        ('A person who "shall pay a fee ... imports a widget" [1].', False),
        # Words of another passage than the one cited beside them.
        ('The fee is "six months" [1].', False),
        ('The fee is "six months" [2].', True),
    ],
)
def test_every_quotation_long_or_short_is_looked_for_in_what_it_cites(said, ok):
    passages = [passage("old", "sec_7", OLD, FEE), passage("old", "sec_9", OLD, "Prison for six months.")]
    assert [q["ok"] for q in check_quotes(said, passages)] == [ok]


def test_an_answer_tells_the_writer_of_the_change_and_sends_the_sources_before_the_words():
    model = Model()
    events = list(answer(Library(), model, Spend(), "What is the fee?", [], "ng"))
    kinds = [e["type"] for e in events]
    assert kinds[0] == "step" and kinds.index("sources") < kinds.index("text") and kinds[-1] == "done"
    items = next(e for e in events if e["type"] == "sources")["items"]
    assert [i["anchor_id"] for i in items] == ["old:sec_7", "old:sec_8", "new:sec_2"]
    assert items[0]["changes"][0]["by"].startswith(NEW)
    assert f"LATER CHANGE: Amended by {NEW}, sec_2 (passage [3])" in model.asked
    assert events[-1]["cited"] == [2] and events[-1]["status"] == "ok"


def test_a_failure_is_told_in_plain_words():
    events = list(answer(Library(fail="status 500"), Model(), Spend(), "What is the fee?", [], "ng"))
    assert events[-1]["type"] == "error" and "500" not in events[-1]["message"]


# ---------- who may ask, and how much ----------
ASKED = {"question": "What is the fee?", "jurisdiction": "ng"}


@pytest.mark.parametrize(
    "sent",
    [
        {}, {"question": "  ", "jurisdiction": "ng"}, {"question": "x" * (MAX_QUESTION + 1), "jurisdiction": "ng"},
        {"question": "What?", "jurisdiction": "rw"}, {"question": "What?", "jurisdiction": ["ng"]},
        ASKED | {"history": [{"question": "a", "answer": "b", "sources": [{"n": 1, "source_id": "old"}]}]},
        ASKED | {"history": [{"question": "a", "answer": "b", "sources": "all"}]},
        ASKED | {"history": "all"}, ASKED | {"history": [{"question": "What?"}]},
    ],
)  # fmt: skip
def test_a_question_that_cannot_be_answered_is_refused(sent):
    with pytest.raises(AccountError) as refused:
        read(sent)
    assert refused.value.status == 400


def test_the_days_spending_stops_at_its_limit():
    assistant = Assistant(Library(), Model(cost=0.6), daily_dollars=1.0)
    for _ in range(2):
        assert list(assistant.ask("p1", ASKED))
    with pytest.raises(AccountError) as refused:
        assistant.ask("p2", ASKED)
    assert refused.value.code == "daily_limit"


def test_a_person_has_two_answers_at_a_time_and_a_stopped_one_makes_room():
    assistant = Assistant(Library(), Model(cost=0))
    first, second = assistant.ask("p1", ASKED), assistant.ask("p1", ASKED)
    next(first)
    with pytest.raises(AccountError) as refused:
        assistant.ask("p1", ASKED)
    assert refused.value.code == "already_answering"
    assert next(assistant.ask("p2", ASKED))
    first.close()  # what a stopped or closed page does
    assert next(assistant.ask("p1", ASKED)) and next(second)


class Counted:
    """An allowance that only notes what it is told."""

    def __init__(self, elsewhere=0.0):
        self.costs, self.elsewhere = [], elsewhere

    def check(self, person_id, organisation_id):
        return organisation_id

    def spent_today(self):
        return self.elsewhere + sum(self.costs)

    def record(self, person_id, organisation_id, dollars):
        self.costs.append(dollars)


def test_the_days_limit_is_one_for_every_copy_of_the_service():
    with pytest.raises(AccountError) as refused:
        Assistant(Library(), Model(cost=0), daily_dollars=1.0).ask("p1", ASKED, Counted(elsewhere=1.0))
    assert refused.value.code == "daily_limit"
    assert list(
        Assistant(Library(), Model(cost=0), daily_dollars=1.0).ask("p1", ASKED, Counted(elsewhere=0.9))
    )


def test_an_answer_or_a_stopped_one_is_counted_and_a_failed_one_is_not():
    def costs(library, model, stop_at=None):
        counted = Counted()
        events = Assistant(library, model).ask("p1", ASKED, counted)
        for line in events:
            if stop_at and json.loads(line)["type"] == stop_at:
                events.close()
        return counted.costs

    assert costs(Library(), Model(cost=0.2)) == [0.2]
    assert costs(Library(), Model(cost=0.2, end="cut_short")) == [0.2]
    assert costs(Library(), Model(cost=0.2), stop_at="text") == [0.2]
    assert costs(Library(), Model(cost=0.2), stop_at="done") == [0.2]  # once, not twice
    assert costs(Library(), Model(cost=0.2), stop_at="step") == []  # nothing was spent yet
    assert costs(Library(), Model(cost=0.2, end="refused")) == []
    assert costs(Library(), Model(words="", cost=0.2)) == []
    assert costs(Library(fail="status 500"), Model(cost=0.2)) == []


@pytest.mark.parametrize("version", ["2.3", "2.4"])  # how servers tell of a reader who left differs
def test_a_reader_who_leaves_ends_the_answer_and_it_is_counted(version):
    counted, sent = Counted(), []
    events = Assistant(Library(), Model(cost=0.2)).ask("p1", ASKED, counted)

    async def serve():
        gone = asyncio.Event()

        async def receive():
            await gone.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)
            if b'"type": "text"' in message.get("body", b""):
                gone.set()
                if version == "2.4":
                    raise OSError
                await asyncio.sleep(5)  # still sending when the reader is found to have left

        scope = {"type": "http", "asgi": {"spec_version": version}}
        await AnswerStream(events)(scope, receive, send)

    if version == "2.4":
        with pytest.raises(ClientDisconnect):
            asyncio.run(serve())
    else:
        asyncio.run(serve())
    assert counted.costs == [0.2] and not any(b'"done"' in m.get("body", b"") for m in sent)


def test_a_stopped_answer_still_costs_what_was_sent_and_written():
    def stream(request):
        lines = [{"type": "response.output_text.delta", "delta": "x" * 4000}] * 2
        return httpx.Response(200, text="".join(f"data: {json.dumps(x)}\n\n" for x in lines))

    model = provider.Model("sk-test", client=httpx.Client(transport=httpx.MockTransport(stream)))
    spend = Spend()
    words = model.write(spend, "r" * 2000, [{"role": "user", "content": "q" * 6000}], room=100)
    next(words)
    words.close()
    assert spend.dollars == pytest.approx((2000 * 2 + 1000 * 10) / 1e6)


BEFORE = {
    "question": "What is the fee?", "answer": "It is five hundred naira [2]. See also [7].",
    "sources": [{"n": 2, "source_id": "new", "anchor_id": "new:sec_2"}],
}  # fmt: skip


def test_a_message_that_only_rewords_is_written_from_the_same_provisions_without_a_search():
    model = Model("Five hundred [1].", rewords="last_answer")
    events = list(answer(Library(), model, Spend(), "Shorter, please", [BEFORE], "ng"))
    items = next(e for e in events if e["type"] == "sources")["items"]
    assert [i["anchor_id"] for i in items][:1] == ["new:sec_2"]
    assert model.called == ["searches"]  # asked what to search for, and never to choose between findings
    assert model.messages[1]["content"] == "It is five hundred naira [1]. See also."


@pytest.mark.parametrize(
    "before", [[], [BEFORE | {"sources": [{"n": 2, "source_id": "new", "anchor_id": "gone"}]}]]
)
def test_a_rewording_with_nothing_to_reword_is_searched_for(before):
    events = list(answer(Library(), Model(rewords="last_answer"), Spend(), "Shorter, please", before, "ng"))
    items = next(e for e in events if e["type"] == "sources")["items"]
    assert items[0]["source_id"] == "old"


def site(assistant, pending=(), signed_in=True):
    accounts = MagicMock()
    accounts.resume.return_value = {"person_id": "p1", "csrf": "token"} if signed_in else None
    accounts.person.return_value = {"policies_pending": list(pending)}
    accounts.organisations.return_value = []
    accounts.access.return_value = {"state": "active", "tier": {"allowance": {"ai_messages": 200}}}
    accounts._actor.return_value = ("person", "act_1")
    accounts._t.side_effect = lambda conn, name: name
    accounts.engine.connect.return_value.__enter__.return_value.scalar.return_value = 0
    accounts.engine.begin.return_value.__enter__.return_value.scalar.return_value = 250_000
    app = FastAPI()
    app.mount("/console", create_console_app(accounts, None, assistant=assistant))
    return TestClient(app)


def test_only_a_signed_in_person_whose_account_is_set_up_may_ask():
    assistant, path = Assistant(Library(), Model()), "/console/api/v1/ask"
    token = {"X-CSRF-Token": "token"}
    assert site(assistant, signed_in=False).get(path).status_code == 401
    assert site(None).get(path).status_code == 404
    assert site(assistant, pending=["terms"]).get(path).status_code == 403
    ready = site(assistant)
    assert ready.get(path).json()["jurisdictions"] == [{"id": "ng", "name": "Nigeria"}]
    assert ready.post(path, json=ASKED).status_code == 403  # another site's page has no token
    assert ready.post(path, json={"question": ""}, headers=token).status_code == 400
    assert ready.post(path, json=ASKED, headers=token).status_code == 400  # whose allowance is not said
    told = ready.post(path, json=ASKED | {"organisation": "org_1"}, headers=token)
    assert told.status_code == 200 and told.headers["cache-control"] == "no-store"
    done, usage = [json.loads(line) for line in told.text.splitlines()][-2:]
    assert done["type"] == "done" and usage["type"] == "usage" and usage["usage"]["used_percent"] == 11


def test_the_assistant_is_off_unless_it_is_turned_on(monkeypatch, store):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    for name in ("ALVARY_ASK", "ALVARY_ASK_LIBRARY"):
        monkeypatch.delenv(name, raising=False)
    assert Assistant.from_environment(store) is None
    monkeypatch.setenv("ALVARY_ASK", "1")
    assert Assistant.from_environment(store).library.store is store
    monkeypatch.setenv("ALVARY_ASK_LIBRARY", "https://x.test/")
    assert Assistant.from_environment(store).library.base == "https://x.test"


def test_sign_in_returns_to_the_console_or_the_assistant_and_nowhere_else():
    assert RETURN.match("/ask") and RETURN.match("/console/keys")
    for elsewhere in (
        "/asked",
        "/ask/../x",
        "//ask",
        "https://example.org/ask",
        "/ask?next=//x",
        "/console/ask\n",
    ):
        assert not RETURN.fullmatch(elsewhere)


@pytest.mark.parametrize(
    "statuses, calls, works", [([400, 200], 2, True), ([400, 400], 2, False), ([401], 1, False)]
)
def test_a_refused_request_is_sent_once_more_and_its_words_are_never_shown(statuses, calls, works):
    sent = []

    def handler(request):
        status = statuses[len(sent)]
        sent.append(status)
        if status != 200:
            return httpx.Response(status, json={"error": {"code": "bad", "message": "your key sk-secret"}})
        call = {"type": "function_call", "name": "searches", "arguments": '{"queries": ["fee"]}'}
        return httpx.Response(200, json={"output": [call], "usage": {"input_tokens": 1, "output_tokens": 1}})

    model = provider.Model("sk-test", client=httpx.Client(transport=httpx.MockTransport(handler)))
    try:
        got = model.call(Spend(), "", "What?", {"name": "searches", "parameters": {}}, effort="low")
        assert works and got == {"queries": ["fee"]}
    except provider.ModelError as e:
        assert not works and "secret" not in str(e)
    assert len(sent) == calls


def test_a_refused_search_waits_its_turn_and_no_more_than_four_run_at_once(monkeypatch):
    monkeypatch.setattr("api.ask.library.time.sleep", lambda s: None)
    lock, now, most, asked = threading.Lock(), [0], [0], [0]

    def handler(request):
        with lock:
            now[0] += 1
            asked[0] += 1
            most[0], refuse = max(most[0], now[0]), asked[0] <= 3
        threading.Event().wait(0.01)
        with lock:
            now[0] -= 1
        said = "rate_limited: try again in 3 seconds." if refuse else '{"evidence": []}'
        return httpx.Response(200, json={"result": {"isError": refuse, "content": [{"text": said}]}})

    library = SiteLibrary("https://x.test", httpx.Client(transport=httpx.MockTransport(handler)))
    with ThreadPoolExecutor(12) as pool:
        assert list(pool.map(lambda i: library.search(f"fee {i}", "ng"), range(12))) == [[]] * 12
    assert most[0] <= 4 and asked[0] == 15


def test_a_paragraph_without_an_address_is_passed_over():
    words = "Whereas it is so.\nEvery fee is paid."
    text = {
        "text": {"language": "en"},
        "canonical_text": words,
        "nodes": [
            {"kind": "paragraph", "start_byte": 0, "end_byte": 17, "depth": 1},
            {"id": "n1", "kind": "section", "locator": "sec_1", "start_byte": 18, "end_byte": len(words)},
        ],
    }
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(
                200, json=text if r.url.path.endswith("/text") else {"id": "a", "title": "Fees Act 2001"}
            )
        )
    )
    [only] = SiteLibrary("https://x.test", client).sections("a")
    assert only.anchor_id == "n1" and only.text == "Every fee is paid."


def test_a_circular_with_no_numbered_part_is_read_as_one_provision():
    words = "To all banks.\nThe daily limit is N50,000.\nPlease comply."
    nodes = [
        {"id": "d1", "kind": "document", "locator": "document", "start_byte": 0, "end_byte": len(words)},
        {"id": "t1", "kind": "table", "locator": "document__table_1", "start_byte": 14, "end_byte": 41},
    ]
    record = {"text": {"language": "en"}, "canonical_text": words, "nodes": nodes}
    library = SiteLibrary("https://x.test", MagicMock())
    library._site = lambda path, *_: (
        record if path.endswith("/text") else {"id": "a", "title": "Daily Limits"}
    )
    [only] = library.sections("a")
    assert (only.anchor_id, only.text, only.heading) == ("d1", words, "Daily Limits")
    assert only.citation == "Daily Limits"
    piece = only.but(anchor_id="t1", locator="document__table_1", text="The daily limit is N50,000.")
    assert texts.whole(piece, [only]).text == words
    # A law with numbered parts is still read by them alone.
    nodes.append({"id": "s1", "kind": "section", "locator": "sec_1", "start_byte": 14, "end_byte": 41})
    assert [p.anchor_id for p in library.sections("a")] == ["s1"]


# ---------- whole sections, long ones, and copies that leave changes out ----------
def test_a_piece_found_by_a_search_is_read_as_the_whole_section():
    library, model = Library(), Model()
    full = FEE + "\n\n(2) The fee is paid within seven days."
    library.held["old"][0] = passage("old", "sec_7", OLD, full, "Fees")
    library.search = lambda query, jurisdiction: [passage("old", "sec_7", OLD, FEE, "Fees")]
    list(answer(library, model, Spend(), "What is the fee?", [], "ng"))
    assert "within seven days" in model.asked


def test_a_long_section_is_offered_in_portions_and_only_the_chosen_one_is_read():
    lines = [f"({n}) Rule number {n} " + "of the schedule" * 30 for n in range(1, 41)]
    long = passage("old", "sch_1", OLD, "\n\n".join(lines), "SCHEDULE")
    cut = texts.portions(long)
    assert len(cut) > 2 and [p.part for p in cut] == list(range(1, len(cut) + 1))
    assert all(len(p.text) <= texts.PORTION for p in cut)
    assert "".join(p.text for p in cut).replace("\n", "") == long.text.replace("\n", "")
    assert "Rule number 1 " in research.outline(cut[0]) and "Rule number 40" not in research.outline(cut[0])
    piece = long.but(text=lines[-1])
    assert texts.whole(piece, cut).part == len(cut)
    stray = passage("old", "sec_9__para_2", OLD, lines[0])  # numbered as part of a section it is not in
    assert texts.whole(stray, [passage("old", "sec_9", OLD, "Another rule."), *cut]).part == 1
    assert texts.whole(piece.but(text="words from nowhere"), cut) == piece.but(text="words from nowhere")

    library, model = Library(), Model()
    library.held["old"].append(long)
    library.search = lambda query, jurisdiction: [piece]
    events = list(answer(library, model, Spend(), "What is rule 40?", [], "ng"))
    assert "Rule number 40" in model.asked and "Rule number 1 " not in model.asked
    shown = next(e["items"] for e in events if e["type"] == "sources")
    assert shown[0]["part"] == len(cut) and shown[0]["anchor_id"] == long.anchor_id


def test_a_search_does_not_name_the_country():
    assert research.unplaced("Nigeria Supreme Court civil appeal", "ng") == "Supreme Court civil appeal"
    assert research.unplaced("Nigerian minimum wage in Nigeria", "ng") == "minimum wage"
    assert (
        research.unplaced("citizenship of Nigeria by registration", "ng")
        == "citizenship of Nigeria by registration"
    )
    assert research.unplaced("Nigeria", "ng") == "Nigeria"


def test_a_section_is_chosen_by_its_own_number_and_not_by_its_line(monkeypatch):
    """The first section is printed after a long one cut in portions, so no line has its section's number."""
    long = passage("old", "sec_1", OLD, "\n".join(["Words of the law. " * 20] * 40), "Interpretation")
    rest = [passage("old", f"sec_{n}", OLD, f"Rule {n}.", f"Heading {n}") for n in range(2, 9)]
    other = [passage("new", f"sec_{n}", NEW, f"New rule {n}.") for n in range(1, 9)]
    lists = {"old": texts.portions(long) + rest, "new": other}
    monkeypatch.setattr(research, "SHORT_LAW", 0)  # only what was chosen
    model, seen = MagicMock(), {}

    def call(spend, system, asked, tool, effort):
        seen["asked"] = asked
        return {
            "keep": [],
            "add": ["1/7 s. 7 Heading 7", "2/7", "[1/1.2]", "9/9", "7", ""],
            "search_again": [],
        }

    model.call = call
    found = {p.key: p for p in (rest[0], other[0])}
    with ThreadPoolExecutor(2) as pool:
        chosen, _ = research.pick(model, Spend(), "?", found, lists, [], pool=pool)
    assert [(p.source_id, p.locator, p.part) for p in chosen] == [
        ("old", "sec_7", 0),
        ("new", "sec_7", 0),
        ("old", "sec_1", 2),
    ]
    assert "1/7 s. 7 Heading 7" in seen["asked"] and "2/7 s. 7" in seen["asked"]


def test_a_section_either_choice_takes_is_read_and_one_choice_may_fail():
    parts = [passage("old", f"sec_{n}", OLD, "Words of the law. " * 100, f"Heading {n}") for n in range(1, 9)]
    found, model = {parts[0].key: parts[0]}, MagicMock()

    def chosen(*answers):
        model.call.side_effect = answers
        with ThreadPoolExecutor(1) as pool:
            got, again = research.pick(model, Spend(), "?", found, {"old": parts}, [], pool=pool)
        return [p.locator for p in got], again

    one = {"keep": ["A"], "add": ["1/3", "1/5"], "search_again": ["fees"]}
    two = {"keep": [], "add": ["1/5", "1/7"], "search_again": ["fees", "fines"]}
    # What both chose comes first, so a size limit takes it last.
    assert chosen(one, two) == (["sec_5", "sec_1", "sec_3", "sec_7"], ["fees", "fines"])
    down = provider.ModelError("status 500")
    assert chosen(down, two) == chosen(two, {}) == (["sec_5", "sec_7"], ["fees", "fines"])
    assert chosen({}, {}) == (["sec_1"], [])
    with pytest.raises(provider.ModelError):
        chosen(down, down)


def test_a_short_law_is_read_whole_once_any_of_it_is_chosen():
    short = [passage("old", f"sec_{n}", OLD, f"Rule {n}.") for n in range(1, 5)]
    long = [passage("new", f"sec_{n}", NEW, "Words of the law. " * 200) for n in range(1, 5)]
    lists = {"old": short, "new": long}
    assert research.rest_of_short([short[1], long[1]], lists) == [short[0], short[2], short[3]]
    assert research.rest_of_short([long[1]], lists) == []


def test_a_law_is_found_by_its_title_only_when_the_title_has_the_telling_words():
    laws = [
        Law("just", "Justices of the Supreme Court Act, 1964", 1964, None, "", None, True),
        Law("court", "Supreme Court Act", None, None, "", None, True),
        Law("wage00", "National Minimum Wage (Amendment) Act 2000", 2000, None, "", None, True),
        Law("wage11", "National Minimum Wage (Amendment) Act 2011", 2011, None, "", None, True),
        Law("scan", "Supreme Court Rules", 2020, None, "", None, False),
        Law("tax", "Nigeria Tax Act, 2025", 2025, None, "", None, True),
    ]
    library = Library()
    library.catalogue = lambda query, jurisdiction: laws
    with ThreadPoolExecutor(2) as pool:

        def ids(*names):
            return [x.id for x in research.named(library, list(names), "ng", pool)]

        assert ids("Supreme Court Act")[0] == "court" and "scan" not in ids("Supreme Court Act")
        assert ids("National Minimum Wage Act 2019")[0] == "wage11"
        assert ids("Personal Income Tax Act") == ids("Labour Act") == ids("the Act") == ids() == []
        library.fail = "down"
        library.catalogue = lambda query, jurisdiction: library._ok()
        assert ids("Supreme Court Act") == []


def test_the_model_chooses_from_the_titles_held_when_they_can_be_listed():
    """The words of the question are in neither the law's title nor what the search found."""
    library, model, seen = Library(), Model(), []
    library.held["seizure"] = [passage("seizure", "sec_3", "Seizures Act", "No execution without consent.")]
    library.laws["seizure"] = Law("seizure", "Seizures Act", 2018, "repealed", "", None, True)

    def call(spend, system, asked, tool, effort):
        seen.append((asked, tool))
        if tool["name"] == "searches":
            return {"queries": ["vehicles"], "rewords": "no", "laws": laws}
        return {"keep": [], "add": ["2/3"] if "of Seizures Act:" in asked else ["1/7"], "search_again": []}

    model.call = call

    def read(titles):
        seen.clear()
        library.titles = titles
        events = list(answer(library, model, Spend(), "Can its vehicles be taken?", [], "ng"))
        return [i["source_id"] for i in next(e for e in events if e["type"] == "sources")["items"]]

    laws = [3, 9, 0, True, "Seizures Act"]
    assert "seizure" in read(lambda where: list(library.laws.values()))
    asked, tool = seen[0]
    assert asked.startswith(f"Laws held:\n1. {OLD}\n") and "3. Seizures Act (no longer in force)\n" in asked
    assert tool["parameters"]["properties"]["laws"]["items"] == {"type": "integer"}

    # When they cannot be listed the model is asked for names, as before.
    def fails(where):
        raise LibraryError("busy")

    laws = ["Seizures Act"]
    for titles in (lambda where: [], fails):
        assert "seizure" in read(titles)
        assert seen[0][0].startswith("Question:") and seen[0][1] is research.PLAN_TOOL


def test_a_title_that_only_says_who_was_written_to_is_listed_with_how_the_letter_begins():
    assert texts.says_nothing("Letter to All Deposit Money Banks, Non-Bank Financial Institutions and Other Financial Institutions")  # fmt: skip
    for title in ("Letter to All Microfinance Banks on the Revised Inclusion Targets", "Supreme Court Act"):
        assert not texts.says_nothing(title)
    begins = "Banks are reminded that opening accounts for anyone who trades in cryptocurrency is prohibited, and that such accounts must be closed."
    letter = "\n".join(["CENTRAL BANK", "LETTER TO ALL " + "DEPOSIT MONEY BANKS AND " * 8, begins, "Yours"])
    assert texts.opening(letter) == begins and texts.opening("Short.\nLines.") == ""

    library, model = Library(), Model()
    law = Law("new", "Letter to All Banks", 2021, None, "", None, True, about=begins)
    library.titles = lambda where: [library.laws["old"], law]
    asks = []
    choose = model.call
    model.call = lambda spend, system, asked, tool, effort: (asks.append(asked), choose(spend, system, asked, tool))[1]  # fmt: skip
    list(answer(library, model, Spend(), "May a bank serve a crypto trader?", [], "ng"))
    assert f"1. {OLD}\n2. Letter to All Banks (begins: {begins})\n" in asks[0]


@pytest.mark.parametrize("listed", [True, False])
def test_a_piece_of_a_law_ranked_low_is_still_read_whole(listed):
    """Only the best laws are opened at once. One lower down, whether named from the list or picked from the
    results, was given to the writer as the one line the search had found."""
    library, model = Library(), Model()
    line, title = "Banks shall open sixty-four new accounts a month.", "Letter on Targets"
    letter = passage("letter", "document", title, f"LETTER ON TARGETS\nTo all banks.\n{line}")
    library.held["letter"], library.laws["letter"] = (
        [letter],
        Law("letter", title, 2019, None, "", None, True),
    )
    others = [passage(f"x{n}", "sec_1", f"Act {n}", f"Rule {n} on banks.") for n in range(research.MAX_LAWS)]
    library.held |= {p.source_id: [p] for p in others}
    library.laws |= {p.source_id: Law(p.source_id, p.title, 2000, None, "", None, True) for p in others}
    library.search = lambda query, where: [*others, letter.but(text="LETTER ON TARGETS")]
    library.titles = lambda where: [library.laws["letter"]] if listed else []

    def call(spend, system, asked, tool, effort):
        if tool["name"] == "searches":
            return {"queries": ["targets"], "rewords": "no", "laws": [1] if listed else []}
        shown = next(x for x in asked.split("\n") if x.endswith(f"] {letter.citation} · "))
        return {"keep": [shown[1 : shown.index("]")]], "add": [], "search_again": []}

    model.call = call
    events = list(answer(library, model, Spend(), "How many accounts?", [], "ng"))
    items = next(e for e in events if e["type"] == "sources")["items"]
    assert [i["text"] for i in items if i["source_id"] == "letter"] == [letter.text]


def test_the_rule_a_circular_states_before_its_numbered_points_is_read_too():
    rule = "No complaint may go back more than six years, except in the cases below. " * 7
    contents, points = "Contents: 1. Fraud. " * 30, "1. Fraud.\n2. Pending complaints."
    words = f"{contents}\n{rule}\n{points}"
    at = [0, len(contents) + 1, len(contents) + len(rule) + 2, len(words)]
    nodes = [
        {"id": "d1", "kind": "document", "locator": "document", "start_byte": 0, "end_byte": at[3]},
        {"kind": "contents", "start_byte": 0, "end_byte": len(contents)},
        {"kind": "paragraph", "start_byte": at[1], "end_byte": at[1] + len(rule)},
        {"id": "s1", "kind": "section", "locator": "sec_1", "start_byte": at[2], "end_byte": at[2] + 9},
        {"id": "s2", "kind": "section", "locator": "sec_2", "start_byte": at[2] + 10, "end_byte": at[3]},
    ]
    record = {"text": {"language": "en"}, "canonical_text": words, "nodes": nodes}
    library = SiteLibrary("https://x.test", MagicMock())
    library._site = lambda path, *_: record if path.endswith("/text") else {"id": "a", "title": "Time Bar"}
    first, *rest = library.sections("a")
    assert (first.anchor_id, first.text, first.citation) == ("d1", rule.strip(), "Time Bar")
    assert [p.anchor_id for p in rest] == ["s1", "s2"]
    nodes[2]["kind"] = "preamble"  # an Act's opening words are no rule
    assert [p.anchor_id for p in library.sections("a")] == ["s1", "s2"]


def test_the_meaning_of_a_term_in_the_question_is_always_read():
    meanings = "201. In this Act—\n“company” means a body corporate ;\n“small company” means a company with\n(a) turnover of N100m or less ;\n“tax” means a tax."
    rate = passage("tax", "sec_56", "Tax Act", "56. A small company pays at 0%.", "Rates")
    general = passage("tax", "sec_201", "Tax Act", meanings, "Interpretation")
    lists = {"tax": [rate, general]}
    [got] = research.defined("How are small companies taxed?", [rate], lists)
    assert (
        got.key == general.key
        and got.text == "“small company” means a company with\n(a) turnover of N100m or less ;"
    )
    assert research.defined("How are small companies taxed?", [rate, general], lists) == []
    assert research.defined("Who must file?", [rate], lists) == []


def test_the_sections_of_a_law_named_for_its_title_are_listed_with_how_they_begin():
    asked = []
    model = Model()
    model.call = lambda spend, system, words, tool, effort: (
        asked.append(words) or {"keep": ["A"], "add": [], "search_again": []}
    )
    parts = [
        passage("old", "sec_3", OLD, "3. A member holds office for four years.", "Tenure"),
        passage(
            "old",
            "sec_9",
            OLD,
            "Registrar.\n9. There is a Registrar.\nHe is the Chief Executive.",
            "Registrar.",
        ),
    ]
    found, lists = {parts[0].key: parts[0]}, {"old": parts}
    with ThreadPoolExecutor(2) as pool:
        research.pick(model, Spend(), "Who heads it?", found, lists, [], ["old"], pool=pool, titled=["old"])
        assert "1/9 s. 9 Registrar. 9. There is a Registrar. / He is the Chief Executive." in asked[0]
        research.pick(model, Spend(), "Who heads it?", found, lists, [], ["old"], pool=pool)
        assert "Chief Executive" not in asked[-1]


def test_a_section_with_a_heading_that_hides_it_is_found_by_its_own_words():
    tax = [passage("old", f"sec_{n}", OLD, f"Rule {n} on profits and fees.", "Profits") for n in range(1, 30)]
    hidden = passage("old", "sec_50", OLD, "50. General.\nPay for loss of employment is exempt up to a limit.", "Personal injury")  # fmt: skip
    got = research.inside(["loss of employment pay"], [[*tax, hidden]], set(), 8)
    assert got[0].key == hidden.key and got[0].matched.startswith("Pay for loss")
    assert research.inside(["loss of employment pay"], [[*tax, hidden]], {hidden.key}, 8) == []

    library, model = Library(), Model()
    library.held["old"] += [*tax, hidden]
    model.call = lambda spend, system, asked, tool, effort: (
        {"queries": ["loss of employment pay"], "rewords": "no", "laws": []}
        if tool["name"] == "searches"
        else {
            "keep": ["1/50 s. 50"] if "exempt up to a limit" in asked else [],
            "add": [],
            "search_again": [],
        }
    )
    list(answer(library, model, Spend(), "Is my sack pay taxed?", [], "ng"))
    assert "exempt up to a limit" in model.asked


def test_a_section_that_a_chosen_one_refers_to_is_read_with_it():
    chosen = passage(
        "old", "sec_7", OLD,
        "Subject to section 8 (2), tax is charged at the rate in the Fourth Schedule. Section 9 of the Customs Act applies.",
    )  # fmt: skip
    others = [passage("old", at, OLD, "Words.") for at in ("sec_8", "sec_9", "sch_4", "sec_10")]
    got = research.referred([chosen], {"old": [chosen, *others]})
    assert [p.locator for p in got] == ["sec_8", "sch_4"]


def test_of_the_sections_named_in_a_list_the_one_that_answers_the_question_is_read():
    chosen = passage(
        "old", "sch_5", OLD, "CODE OF CONDUCT\nSections 66, 107 (1), 172 and 292\nSections 5 and 6 of the Police Act apply.",
    )  # fmt: skip
    others = [
        passage("old", "sec_66", OLD, "No person shall be qualified for election if he is a lunatic."),
        passage("old", "sec_107", OLD, "No person shall be qualified for a House of Assembly."),
        passage("old", "sec_172", OLD, "A public officer shall observe the Code."),
        passage(
            "old", "sec_292", OLD, "A judge shall not after leaving office appear as a legal practitioner."
        ),
        passage("old", "sec_6", OLD, "A retired judge may appear as a legal practitioner."),
        passage("old", "sec_293", OLD, "A retired judge may appear as a legal practitioner."),
    ]
    lists = {"old": [chosen, *others]}
    got = research.pointed(["may a retired judge appear as a legal practitioner"], [chosen], lists)
    assert got[0].locator == "sec_292"
    assert not {"sec_6", "sec_293"} & {p.locator for p in got}
    assert research.pointed(["may a retired judge appear"], [chosen, *others], lists) == []


def test_a_section_named_by_what_was_chosen_is_left_when_it_is_not_near_the_question():
    chosen = passage("old", "sch_5", OLD, "FORMS\nSection 900")
    meanings = passage(
        "old", "sec_1", OLD, '"Minister" means the Minister ;\n"home" has the meaning in section 901 ;\n"Board" means the Board.',
    )  # fmt: skip
    near = [passage("old", f"sec_{n}", OLD, f"A wallet limit of {n} naira a day.") for n in range(2, 20)]
    far = passage("old", "sec_900", OLD, "The day on which a home for children is approved by the State.")
    best = passage("old", "sec_901", OLD, "The wallet limit a day.")
    lists = {"old": [chosen, meanings, far, best, *near]}
    assert research.pointed(["wallet limit a day"], [chosen, meanings], lists) == []


@pytest.mark.parametrize(
    "status, note, told",
    [
        ("in_force", "In force. This text is as enacted and does not include later alterations. Amended by the First Alteration Act, 2010.",
         ["This text is as enacted and does not include later alterations.", "Amended by the First Alteration Act, 2010."]),
        ("in_force", 'In force. Amended by: none. Search words: "amended by". Later amendments may not yet appear online.', []),
        ("superseded", "Superseded in full on July 19, 2024 by the new Guidelines. Read at the bank's site.",
         ["Superseded in full on July 19, 2024 by the new Guidelines."]),
        ("in_force", "", []),
    ],
)  # fmt: skip
def test_what_the_record_says_a_copy_leaves_out_reaches_the_writer(status, note, told):
    library, model = Library(), Model()
    law = Law("old", OLD, 2007, status, note, None, True)
    library.laws["old"] = law
    events = list(answer(library, model, Spend(), "What is the fee?", [], "ng"))
    shown = next(e["items"] for e in events if e["type"] == "sources")
    assert shown[0]["changes_note"] == " ".join(told)
    assert all(x in model.asked for x in told)


def test_our_record_of_a_law_reaches_the_writer_whole_and_once_however_it_is_worded():
    library, model = Library(), Model()
    note = "In force. No circular repeals it, though its fee was raised in 2024 (https://bank.example.test/a.pdf, s. 2)."
    library.laws["old"] = Law("old", OLD, 2007, "in_force", note, None, True)
    model.call = lambda spend, system, asked, tool, effort="low": (
        {"queries": ["widget import fee"], "rewords": "no"}
        if tool["name"] == "searches"
        else {"keep": ["A", "B"], "add": [], "search_again": []}
    )
    library.search = lambda query, jurisdiction: library.held["old"]
    list(answer(library, model, Spend(), "What is the fee?", [], "ng"))
    assert "The Agency may sue." in model.asked
    assert model.asked.count("its fee was raised in 2024") == 1 and "https://" not in model.asked


def test_a_change_recorded_without_its_section_is_told_as_such():
    recorded = {"effect": "words_amended", "amending_citation": "Act 26 of 2018", "affected_locators": [],
                "note": "Amends sections 1 and 2."}  # fmt: skip
    model = Model()
    events = list(answer(Library(reviewed=[recorded]), model, Spend(), "What is the fee?", [], "ng"))
    said = (
        "LATER CHANGE: section not recorded. Amended by Act 26 of 2018. What it did: Amends sections 1 and 2."
    )
    assert said in model.asked
    told = next(e["items"] for e in events if e["type"] == "sources")[0]["changes"]
    assert [(c["whole"], c["did"]) for c in told if c["by"] == "Act 26 of 2018"] == [
        (True, "Amends sections 1 and 2.")
    ]


@pytest.mark.parametrize("heard", ["whole_conversation", "last_answer"])
def test_rewording_the_whole_conversation_is_written_from_all_of_it(heard):
    model = Model(rewords=heard)
    history = [
        {"question": f"Question {n}?", "answer": f"Answer {n} [1].",
         "sources": [{"n": 1, "source_id": "old", "anchor_id": f"old:sec_{at}"}]}
        for n, at in ((1, 8), (2, 7), (3, 7), (4, 7))
    ]  # fmt: skip
    list(answer(Library(), model, Spend(), "Put all of that in three sentences.", history, "ng"))
    assert model.called == ["searches"]
    assert "The Agency may sue." in model.asked and FEE in model.asked
    assert "every earlier answer" in model.asked
    assert [m["content"] for m in model.messages if m["role"] == "assistant"][0].startswith("Answer 1")


def test_a_law_without_indexable_words_is_not_a_match():
    other = passage("other", "sec_1", "Other", "——")
    assert research.inside(["fee"], [[other]], set(), 2) == []


def test_a_cross_reference_can_never_replace_an_existing_selection(monkeypatch):
    selected = [passage("old", f"sec_{n}", OLD, "text") for n in range(research.MAX_PASSAGES)]
    extra = passage("old", "sec_99", OLD, "extra")
    monkeypatch.setattr(research, "pick", lambda *args, **options: (selected, []))
    monkeypatch.setattr(research, "pointed", lambda *args: [extra])
    library = Library()
    library.held["old"] = selected + [extra]
    library.search = lambda *args: selected[:1]
    with ThreadPoolExecutor(4) as pool:
        events = list(research.research(library, Model(), Spend(), "What is the fee?", [], "ng", pool))
    assert events[-1] == ("found", selected)


def test_one_change_met_from_two_laws_is_told_once_and_never_as_a_change_to_the_earlier_act():
    from api.ask.answer import shown
    from api.ask.changes import Change

    def passage(source, title, change):
        return Passage(f"v-{source}", source, title, "sec_1", f"{title}, s. 1", "", "The words.", "",
                       "in_force").but(changes=(change,))  # fmt: skip

    same = {"effect": "Replaced", "by_title": "Levies (Amendment) Act, 2024", "by_source": None, "by_provision": "s. 7",
            "words": "", "found": "reviewed", "event": "evt_1"}  # fmt: skip
    away = passage("act-2019", "Act, 2019", Change(**same, of="s. 38 of Levies Act, Cap. 12"))
    own = passage("main", "Levies Act", Change(**same))
    alone = shown([away], {})
    assert (
        "LATER CHANGE TO ANOTHER LAW: s. 38 of Levies Act, Cap. 12, in words this section had put there."
        in alone
    )
    assert "The words below are this law's own, and did not change." in alone
    both = shown([own, away], {})
    assert both.count("Replaced by s. 7") == 1 and "the same change as at [1]; tell it once." in both
