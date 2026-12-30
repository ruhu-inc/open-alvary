"""scripts.stripe_setup against a small stand-in for Stripe: it makes what card payments need, once, at the
approved prices, and never changes a price people may be paying."""

import json
from urllib.parse import parse_qsl

import httpx
import pytest
from stripe_stand_in import PRICES, _nested

from accounts.billing import LOOKUP_KEYS, STRIPE_VERSION, StripeClient, StripeConfig
from scripts import stripe_setup
from scripts.stripe_setup import EVENTS, Setup, Wrong


class Stripe:
    def __init__(self):
        self.kept = {
            "products": {},
            "prices": {},
            "webhook_endpoints": {},
            "billing_portal/configurations": {},
        }
        self.posts, self.tax = [], "active"

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v1/")
        if path == "tax/settings":
            return httpx.Response(200, json={"status": self.tax})
        if path == "tax/registrations":
            return httpx.Response(200, json={"data": [], "has_more": False})
        kind = next(k for k in self.kept if path.startswith(k))
        one, things = path.removeprefix(kind).strip("/"), self.kept[kind]
        if request.method == "GET" and one:
            found = things.get(one)
            return httpx.Response(
                200 if found else 404, json=found or {"error": {"code": "resource_missing"}}
            )
        if request.method == "GET":
            lookup = request.url.params.get("lookup_keys[]")
            data = [t for t in things.values() if not lookup or t.get("lookup_key") == lookup]
            return httpx.Response(200, json={"data": data, "has_more": False})
        sent = _nested(parse_qsl(request.content.decode()))
        self.posts.append((path, sent))
        made = things.get(one) or {"id": sent.get("id") or f"{kind[:2]}_{len(things)}", "active": True}
        made |= sent
        if kind == "prices":
            made["unit_amount"] = int(made["unit_amount"])
        if kind == "webhook_endpoints" and not one:
            made |= {"enabled_events": list(sent["enabled_events"].values()), "status": "enabled"}
            made["secret"] = "whsec_new"
        if sent.get("disabled") == "true":
            made["status"] = "disabled"
        things[made["id"]] = made
        return httpx.Response(200, json=made)


def setup(stripe: Stripe, *, apply=True) -> tuple[Setup, list[str]]:
    told: list[str] = []
    client = StripeClient(
        StripeConfig("sk_test_x"), http=httpx.Client(transport=httpx.MockTransport(stripe.handler))
    )
    return Setup(client, apply=apply, say=told.append), told


def test_it_makes_the_approved_prices_and_running_it_again_makes_nothing():
    stripe = Stripe()
    known = setup(stripe)[0].run()
    assert {p["lookup_key"]: p["unit_amount"] for p in stripe.kept["prices"].values()} == PRICES
    assert {p["lookup_key"] for p in stripe.kept["prices"].values()} == set(LOOKUP_KEYS.values())
    assert known["stripe-webhook-secret"] == "whsec_new" and known["stripe-portal-config-id"]
    (endpoint,) = stripe.kept["webhook_endpoints"].values()
    assert endpoint["url"] == "https://open.alvary.ai/console/billing/webhooks/stripe"
    assert endpoint["api_version"] == STRIPE_VERSION and endpoint["enabled_events"] == EVENTS
    before = {kind: len(things) for kind, things in stripe.kept.items()}
    again, told = setup(stripe)
    assert again.run() == {"stripe-portal-config-id": known["stripe-portal-config-id"]}
    assert {kind: len(things) for kind, things in stripe.kept.items()} == before and again.missing == 0
    assert not any("whsec" in line or "sk_" in line for line in told)


def test_every_event_it_asks_for_is_one_billing_reads():
    source = (stripe_setup.TIERS.parent / "billing.py").read_text()
    assert [e for e in EVENTS if f'"{e}"' not in source] == []


def test_without_apply_it_only_says_what_is_missing():
    stripe = Stripe()
    stripe.tax = "pending"
    look, told = setup(stripe, apply=False)
    assert look.run() == {} and stripe.posts == [] and look.missing
    assert any("head office" in line for line in told)


def test_a_price_that_differs_is_told_and_left():
    stripe = Stripe()
    setup(stripe)[0].run()
    next(iter(stripe.kept["prices"].values()))["unit_amount"] = 100
    sent = len(stripe.posts)
    with pytest.raises(Wrong, match="Nothing was changed"):
        setup(stripe)[0].run()
    assert len(stripe.posts) == sent


def test_the_portal_charges_an_upgrade_at_once_and_keeps_the_period_paid_for():
    stripe = Stripe()
    setup(stripe)[0].run()
    (portal,) = stripe.kept["billing_portal/configurations"].values()
    update = portal["features"]["subscription_update"]
    assert update["proration_behavior"] == "always_invoice" and len(update["products"]) == 3
    assert {c["type"] for c in update["schedule_at_period_end"]["conditions"].values()} == {
        "decreasing_item_amount", "shortening_interval",
    }  # fmt: skip
    assert portal["features"]["subscription_cancel"]["mode"] == "at_period_end"


def test_a_new_webhook_replaces_the_old_one_only_when_its_secret_is_kept():
    stripe = Stripe()
    setup(stripe)[0].run()
    renew, _ = setup(stripe)
    assert renew.run(new_webhook=True)["stripe-webhook-secret"] == "whsec_new"
    assert [e["status"] for e in stripe.kept["webhook_endpoints"].values()] == ["enabled", "enabled"]
    renew.drop_replaced()
    assert sorted(e["status"] for e in stripe.kept["webhook_endpoints"].values()) == ["disabled", "enabled"]


@pytest.mark.parametrize("key, args", [("sk_live_x", []), ("sk_test_x", ["--live"]), ("pk_test_x", [])])
def test_a_live_key_is_used_only_on_purpose_and_no_key_is_printed(key, args, monkeypatch, capsys):
    monkeypatch.setenv("STRIPE_SECRET_KEY", key)
    monkeypatch.setattr(stripe_setup, "Setup", None)  # reaching Stripe would fail here
    assert stripe_setup.main(args) == 1
    out = capsys.readouterr()
    assert key not in out.out + out.err


def test_the_values_are_saved_through_standard_input(monkeypatch):
    ran = []

    class Done:
        returncode = 0

    monkeypatch.setattr(
        stripe_setup.subprocess, "run", lambda cmd, **kw: ran.append((cmd, kw.get("input"))) or Done()
    )
    stripe_setup.save("a-project", "stripe-webhook-secret", "whsec_new")
    assert ran[0][1] == b"whsec_new" and "whsec_new" not in json.dumps(ran[0][0])


def test_everything_made_is_marked_as_ours_and_named_on_card_statements():
    stripe = Stripe()
    setup(stripe)[0].run()
    for things in stripe.kept.values():
        assert things and all(t["metadata"]["app"] == "open-alvary" for t in things.values())
    assert {p["statement_descriptor"] for p in stripe.kept["products"].values()} == {"OPENALVARY"}


def test_every_plan_has_the_tax_category_managed_payments_needs_and_another_one_is_left():
    stripe = Stripe()
    setup(stripe)[0].run()
    products = stripe.kept["products"]
    assert {p["tax_code"] for p in products.values()} == {"txcd_10103001"}
    # Products made before: without --apply it is only told, with it the category is added.
    for product in products.values():
        del product["tax_code"]
    look, told = setup(stripe, apply=False)
    look.run()
    assert look.missing == 3 and sum("tax category" in line for line in told) == 3
    setup(stripe)[0].run()
    assert {p["tax_code"] for p in products.values()} == {"txcd_10103001"}
    products["open_alvary_pro"]["tax_code"] = "txcd_other"
    with pytest.raises(Wrong, match="another tax category"):
        setup(stripe)[0].run()
    assert products["open_alvary_pro"]["tax_code"] == "txcd_other"


def test_another_products_portal_settings_are_left_alone():
    stripe = Stripe()
    portals = stripe.kept["billing_portal/configurations"]
    portals["bpc_theirs"] = {"id": "bpc_theirs", "active": True, "metadata": {"app": "another"}}
    setup(stripe)[0].run()
    assert portals["bpc_theirs"] == {"id": "bpc_theirs", "active": True, "metadata": {"app": "another"}}
    assert len(portals) == 2


@pytest.mark.parametrize("given", ["sk_test_full", "rk_live_x"])
def test_the_service_gets_only_a_restricted_key_of_the_same_mode(given, monkeypatch):
    monkeypatch.setattr(stripe_setup.getpass, "getpass", lambda _: given)
    with pytest.raises(Wrong, match="restricted") as refused:
        stripe_setup.service_key(None, live=False)
    assert given not in str(refused.value)
