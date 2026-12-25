"""M11b-03 (M11-T6b, the pack part): a pack is several ordinary monitors made together. What it would
create and what that takes of the plan are shown first; all of it is made or none; nothing changes the
monitors afterwards; and a change that several of them match is shown once."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from test_postgres import pg_engine as pg_engine
from test_postgres_changes import edit
from test_postgres_m11a_issuer import ASSEMBLY, CONSTITUTION, GOVERNMENT, source
from test_postgres_watches import BASE, NIGERIA, change, digests_at, grant, person
from test_postgres_watches import world as world

from accounts.store import AccountError
from changes import worker
from changes.watches import KINDS, MATCHER, PACK_CHANGED, PACK_HELD, PACK_MEMBERS, PACK_NOTICE

pytestmark = pytest.mark.postgres
FOI = "ng-foi-act-2011"
WHOLE = {"name": "Nigeria: every change", "filters": NIGERIA}


def member(authority, name=None):
    return {"name": name or authority, "filters": {"issuer": [authority]}}


class Mailer:
    def __init__(self):
        self.sent = []

    def deliver(self, message, *, before_send=None, idempotency_key=None):
        if before_send is not None and not before_send():
            return "stopped"
        self.sent.append(message)
        return "accepted"


def stored(accounts):
    with accounts.engine.connect() as conn:
        rows = conn.execute(text(f"SELECT * FROM {accounts._t(conn, 'watch')} ORDER BY name")).mappings()
        return [dict(r) for r in rows]


def authority_of(store, work):
    return source(store.load(), work).authority_id


def test_what_can_be_made_together_is_read_from_the_public_catalogue(world, monkeypatch):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    offered = watches.packs(owner, organisation)
    assert (offered["notice"], offered["max_members"]) == (PACK_NOTICE, PACK_MEMBERS)
    nigeria = next(p for p in offered["packs"] if p["id"] == "ng")
    whole, *each = nigeria["members"]
    assert whole["kind"] == "jurisdiction" and whole["filters"] == NIGERIA and whole["public_works"] > 0
    assert {m["filters"]["issuer"][0] for m in each} >= {
        authority_of(store, FOI),
        authority_of(store, CONSTITUTION),
    }
    assert all(m["kind"] == "issuer" and m["public_works"] > 0 and len(m["name"]) <= 100 for m in each)
    assert [m["public_works"] for m in each] == sorted((m["public_works"] for m in each), reverse=True)
    # Every member offered can be made as it is offered.
    found = watches.pack_preview(
        owner,
        organisation,
        {"members": [{"name": m["name"], "filters": m["filters"]} for m in nigeria["members"]]},
    )
    assert found["quota"]["needs"] == len(nigeria["members"])
    # An authority whose records are all withheld is not offered; nor is any, with the filter off.
    lone = authority_of(store, CONSTITUTION)
    others = [s.id for s in store.load().sources if s.authority_id == lone]

    def withhold(corpus):
        for right in corpus.rights:
            if right.source_id in others:
                right.metadata_public = False

    edit(store, withhold)
    after = next(p for p in watches.packs(owner, organisation)["packs"] if p["id"] == "ng")
    assert lone not in {m["filters"].get("issuer", [None])[0] for m in after["members"]}
    monkeypatch.setenv("CHANGES_ISSUER_FILTER", "off")
    assert watches.packs(owner, organisation)["packs"] == []


def test_a_preview_says_exactly_what_would_be_made_and_what_it_takes(world):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")  # Starter: three monitors
    had = watches.create(owner, organisation, {"name": "Mine already", "filters": NIGERIA})
    members = [WHOLE, member(ASSEMBLY, "The Assembly"), member(GOVERNMENT, "The Government")]
    found = watches.pack_preview(owner, organisation, {"members": members})
    assert [(m["name"], m["existing"]) for m in found["members"]] == [
        ("Nigeria: every change", {"id": had["id"], "name": "Mine already"}),
        ("The Assembly", None),
        ("The Government", None),
    ]
    assert found["members"][1]["filters"]["type"] == list(KINDS)  # as it would be saved
    assert found["quota"] == {"limit": 3, "used": 1, "needs": 2, "left": 0} and found["fits"]
    assert found["notice"] == PACK_NOTICE and len(found["consent"]) == 64
    assert len(stored(accounts)) == 1  # a preview makes nothing
    # One more than the plan has room for: said, not cut to fit.
    extra = watches.pack_preview(
        owner,
        organisation,
        {"members": [*members, {"name": "Acts", "filters": NIGERIA | {"class": ["act"]}}]},
    )
    assert extra["quota"] == {"limit": 3, "used": 1, "needs": 3, "left": -1} and not extra["fits"]
    assert extra["consent"] != found["consent"]
    for wrong in (
        None,
        [],
        [WHOLE] * 2,
        [{"name": "", "filters": NIGERIA}],
        [{"name": "x", "filters": NIGERIA, "state": "paused"}],
        [{"name": "x", "filters": {}}],
        [{"name": f"m{n}", "filters": NIGERIA | {"q": f"word{n}"}} for n in range(PACK_MEMBERS + 1)],
        "all",
    ):
        with pytest.raises(AccountError) as refused:
            watches.pack_preview(owner, organisation, {"members": wrong})
        assert refused.value.code == "invalid_input"
    with pytest.raises(AccountError) as unknown:
        watches.pack_preview(owner, organisation, {"members": [member("ng-no-such-body")]})
    assert unknown.value.status == 400


def test_all_of_a_pack_is_made_or_none_and_only_what_was_looked_at(world):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")  # three monitors
    four = [
        WHOLE,
        member(ASSEMBLY),
        member(GOVERNMENT),
        {"name": "Acts", "filters": NIGERIA | {"class": ["act"]}},
    ]
    looked = watches.pack_preview(owner, organisation, {"members": four})
    with pytest.raises(AccountError) as full:
        watches.pack_create(owner, organisation, {"members": four, "consent": looked["consent"]})
    assert (
        full.value.code == "limit_reached"
        and "needs 4 monitors and your plan has 3 left" in full.value.message
    )
    assert stored(accounts) == []  # not the three that would have fitted
    three = four[:3]
    looked = watches.pack_preview(owner, organisation, {"members": three})
    # Without the mark of what was looked at, or with that of another list, nothing is made.
    for consent in (
        None,
        "",
        "0" * 64,
        watches.pack_preview(owner, organisation, {"members": three[:2]})["consent"],
    ):
        with pytest.raises(AccountError) as changed:
            watches.pack_create(owner, organisation, {"members": three, "consent": consent})
        assert (changed.value.code, changed.value.status, changed.value.message) == (
            "pack_changed",
            409,
            PACK_CHANGED,
        )
    # A member renamed, or its filters changed, after the look is another list.
    renamed = [three[0] | {"name": "Renamed"}, *three[1:]]
    with pytest.raises(AccountError) as changed:
        watches.pack_create(owner, organisation, {"members": renamed, "consent": looked["consent"]})
    assert changed.value.code == "pack_changed" and stored(accounts) == []
    # What the plan does not allow refuses the whole pack too.
    with pytest.raises(AccountError) as daily:
        watches.pack_create(
            owner, organisation, {"members": three, "consent": looked["consent"], "email": "daily"}
        )
    assert daily.value.code == "limit_reached" and stored(accounts) == []
    made = watches.pack_create(
        owner, organisation, {"members": three, "consent": looked["consent"], "email": "weekly"}
    )
    assert [w["name"] for w in made["watches"]] == [m["name"] for m in three]
    assert made["quota"] == {"limit": 3, "used": 3, "needs": 0, "left": 0}
    rows = stored(accounts)
    assert len(rows) == 3 and {r["matcher_revision"] for r in rows} == {MATCHER}
    assert len({r["start_revision"] for r in rows}) == 1 and all(r["visibility"] == "private" for r in rows)
    listed = watches.listing(owner, organisation)
    assert listed["limits"]["used"] == 3 and {w["email"] for w in listed["watches"]} == {"weekly"}
    # The same list again: every one is held now, so there is nothing to make.
    again = watches.pack_preview(owner, organisation, {"members": three})
    assert again["quota"]["needs"] == 0 and all(m["existing"] for m in again["members"])
    with pytest.raises(AccountError) as held:
        watches.pack_create(owner, organisation, {"members": three, "consent": again["consent"]})
    assert (held.value.code, held.value.message) == ("invalid_input", PACK_HELD)
    assert len(stored(accounts)) == 3


def test_a_monitor_made_between_the_look_and_the_save_changes_what_would_be_made(world):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    members = [WHOLE, member(ASSEMBLY)]
    looked = watches.pack_preview(owner, organisation, {"members": members})
    watches.create(owner, organisation, {"name": "Made meanwhile", "filters": NIGERIA})
    with pytest.raises(AccountError) as changed:
        watches.pack_create(owner, organisation, {"members": members, "consent": looked["consent"]})
    assert changed.value.code == "pack_changed" and len(stored(accounts)) == 1


def test_each_monitor_of_a_pack_is_ordinary_and_nothing_changes_them_afterwards(world):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    offered = next(p for p in watches.packs(owner, organisation)["packs"] if p["id"] == "ng")
    members = [{"name": m["name"], "filters": m["filters"]} for m in offered["members"][:3]]
    looked = watches.pack_preview(owner, organisation, {"members": members})
    made = watches.pack_create(owner, organisation, {"members": members, "consent": looked["consent"]})[
        "watches"
    ]
    first, second, third = made
    # Each is edited, paused and deleted on its own.
    renamed = watches.update(
        owner, organisation, first["id"], {"name": "Renamed", "revision": first["revision"]}
    )
    assert renamed["name"] == "Renamed"
    watches.update(owner, organisation, second["id"], {"state": "paused", "revision": second["revision"]})
    watches.delete(owner, organisation, third["id"])
    now = {w["id"]: w for w in watches.listing(owner, organisation)["watches"]}
    assert set(now) == {first["id"], second["id"]} and now[second["id"]]["state"] == "paused"
    assert now[first["id"]]["filters"] == first["filters"]
    before = stored(accounts)
    # The pack gains a member (an authority's first public record): no monitor is added or changed.
    newcomer = "ng-new-authority"

    def arrive(corpus):
        model = next(a for a in corpus.authorities if a.id == ASSEMBLY)
        corpus.authorities.append(model.model_copy(update={"id": newcomer, "name": "A New Authority"}))
        source(corpus, FOI).authority_id = newcomer

    edit(store, arrive)
    later = next(p for p in watches.packs(owner, organisation)["packs"] if p["id"] == "ng")
    assert newcomer in {m["filters"].get("issuer", [None])[0] for m in later["members"]}
    assert newcomer not in {m["filters"].get("issuer", [None])[0] for m in offered["members"]}
    worker.match(accounts)
    assert stored(accounts) == before


def test_a_change_that_several_monitors_match_is_shown_once(world):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    members = [
        WHOLE,
        member(authority_of(store, FOI), "FOI's authority"),
        member(authority_of(store, CONSTITUTION), "Other"),
    ]
    if members[1]["filters"] == members[2]["filters"]:
        members.pop()
    looked = watches.pack_preview(owner, organisation, {"members": members})
    made = watches.pack_create(
        owner, organisation, {"members": members, "consent": looked["consent"], "email": "weekly"}
    )
    whole, by_authority = made["watches"][0], made["watches"][1]
    worker.match(accounts)
    change(store, "Changed once.")
    assert worker.match(accounts) == 2  # the country's monitor and the authority's: a union, each on its own
    inbox = watches.inbox(owner, organisation, BASE)
    [item] = inbox["items"]
    assert {item["watch"]["id"], *(w["id"] for w in item["also"])} == {whole["id"], by_authority["id"]}
    assert len(item["also"]) == 1 and not item["read"]
    # Asked for one monitor, it is that monitor's item, with nothing folded into it.
    [own] = watches.inbox(owner, organisation, BASE, watch_id=by_authority["id"])["items"]
    assert own["watch"]["id"] == by_authority["id"] and own["also"] == []
    # Read once, it is read under every monitor that matched it.
    watches.mark_read(owner, organisation, [item["id"]])
    assert watches.inbox(owner, organisation, BASE)["items"][0]["read"]
    assert {w["unread"] for w in watches.listing(owner, organisation)["watches"]} == {0}
    assert watches.inbox(owner, organisation, BASE, unread=True)["items"] == []
    # A second change, read under one monitor only, is still unread in the list of all.
    change(store, "Changed twice.")
    worker.match(accounts)
    newest = watches.inbox(owner, organisation, BASE)["items"][0]
    assert not newest["read"] and len(watches.inbox(owner, organisation, BASE)["items"]) == 2
    # The digest lists each once, names the other monitor, and counts each once.
    mailer = Mailer()
    digests_at(accounts, mailer, datetime.now(UTC) + timedelta(days=8))
    [message] = mailer.sent
    assert "2 changes" in message.subject
    assert message.text.count("- Corrected: ") == 2
    assert message.text.count("Also matched: ") == 2


def test_a_pack_respects_the_plan_and_the_person(world):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    outsider, _ = person(accounts, "bola")
    for call in (
        lambda: watches.packs(outsider, organisation),
        lambda: watches.pack_preview(outsider, organisation, {"members": [WHOLE]}),
        lambda: watches.pack_create(outsider, organisation, {"members": [WHOLE], "consent": "x"}),
    ):
        with pytest.raises(AccountError):
            call()
    looked = watches.pack_preview(owner, organisation, {"members": [WHOLE]})
    with pytest.raises(AccountError) as shared:
        watches.pack_create(
            owner,
            organisation,
            {"members": [WHOLE], "consent": looked["consent"], "visibility": "organisation"},
        )
    assert shared.value.code == "limit_reached" and stored(accounts) == []
    grant(accounts, organisation, "team")
    made = watches.pack_create(
        owner, organisation, {"members": [WHOLE], "consent": looked["consent"], "visibility": "organisation"}
    )
    assert made["watches"][0]["visibility"] == "organisation" and made["quota"]["limit"] > 3


def test_the_console_routes_for_packs(world):
    from test_postgres_console import FakeProvider, app_provider, client, onboard

    from api.console import create_console_app

    store, accounts, watches = world
    fake = FakeProvider()
    browser = client(create_console_app(accounts, app_provider(fake)))
    organisation, headers, _ = onboard(browser, fake)
    path = f"/api/v1/organisations/{organisation}/watch-packs"
    offered = browser.get(path)
    assert offered.status_code == 200 and offered.json()["packs"], offered.text
    members = [WHOLE, member(ASSEMBLY)]
    looked = browser.post(path + "/preview", json={"members": members}, headers=headers)
    assert looked.status_code == 200 and looked.json()["quota"]["needs"] == 2, looked.text
    assert browser.post(path, json={"members": members, "consent": looked.json()["consent"]}).status_code in (
        401,
        403,
    )
    stale = browser.post(path, json={"members": members, "consent": "0" * 64}, headers=headers)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "pack_changed", stale.text
    made = browser.post(path, json={"members": members, "consent": looked.json()["consent"]}, headers=headers)
    assert made.status_code == 201 and len(made.json()["watches"]) == 2, made.text
    listed = browser.get(f"/api/v1/organisations/{organisation}/watches").json()
    assert listed["limits"]["used"] == 2


def test_only_what_is_not_already_held_is_made_and_a_colleagues_private_monitor_is_not_held(world):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    grant(accounts, organisation, "team")
    colleague, _ = person(accounts, "chidi")
    accounts.accept_invitation(
        colleague, accounts.invite(owner, organisation, "chidi@example.org", "developer")
    )
    theirs = watches.create(colleague, organisation, {"name": "Chidi's own", "filters": NIGERIA})
    shared = watches.create(
        colleague,
        organisation,
        {"name": "Shared", "filters": {"issuer": [ASSEMBLY]}, "visibility": "organisation"},
    )
    members = [WHOLE, member(ASSEMBLY), member(GOVERNMENT)]
    looked = watches.pack_preview(owner, organisation, {"members": members})
    # The colleague's private monitor is not the owner's, and is not named to them; the shared one is held.
    assert [m["existing"] for m in looked["members"]] == [None, {"id": shared["id"], "name": "Shared"}, None]
    assert theirs["id"] not in str(looked) and looked["quota"]["used"] == 2 and looked["quota"]["needs"] == 2
    made = watches.pack_create(owner, organisation, {"members": members, "consent": looked["consent"]})
    assert [w["name"] for w in made["watches"]] == [WHOLE["name"], GOVERNMENT]
    assert len(stored(accounts)) == 4


def test_a_change_read_under_one_monitor_only_is_still_unread_in_the_list_of_all(world):
    store, accounts, watches = world
    owner, organisation = person(accounts, "amina")
    for name, filters in (("Country", NIGERIA), ("Authority", {"issuer": [authority_of(store, FOI)]})):
        watches.create(owner, organisation, {"name": name, "filters": filters})
    worker.match(accounts)
    change(store, "Changed.")
    assert worker.match(accounts) == 2
    with accounts.engine.begin() as conn:
        conn.execute(
            text(
                f"INSERT INTO {accounts._t(conn, 'inbox_read')} (inbox_item_id, person_id)"
                f" SELECT min(id), :p FROM {accounts._t(conn, 'inbox_item')}"
            ),
            {"p": owner},
        )
    [item] = watches.inbox(owner, organisation, BASE)["items"]
    assert not item["read"] and len(item["also"]) == 1
    [unread] = watches.inbox(owner, organisation, BASE, unread=True)["items"]
    assert unread["also"] == []  # only the copy still unread
