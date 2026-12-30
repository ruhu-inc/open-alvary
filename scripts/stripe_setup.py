"""Makes in Stripe what card payments need, or checks it is there (accounts/billing.py; docs: stripe-billing §2, §3):
a product and two prices for each plan sold online, the customer portal's settings, and the address Stripe
notifies. Run it with the account's own key; run it again at any time, for it changes nothing that is right.

  python -m scripts.stripe_setup                          say what is there and what is missing
  python -m scripts.stripe_setup --apply                  make what is missing
  python -m scripts.stripe_setup --apply --save-to PROJECT   and put the three values the service reads in PROJECT's
                                                          Secret Manager (stripe-secret-key, stripe-webhook-secret,
                                                          stripe-portal-config-id)

The account is Ruhu, Inc.'s and may hold other products: everything made here is named and marked as OpenAlvary's,
and nothing else is touched.

The key is asked for without showing it, or read from STRIPE_SECRET_KEY, or with --keychain NAME from this Mac's
keychain. The service never gets that key: --save-to asks for a second one, restricted (rk_...) to what the service
does: write Customers, Checkout Sessions, Customer portal, Invoices and Subscriptions; read Prices and Charges.
No key or secret is ever printed. A live key needs --live as well, so a test cannot reach real customers.
The prices are accounts/tiers.json's; one that differs in Stripe is reported and never changed here."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import subprocess
import sys
from pathlib import Path

from accounts.billing import APP, LOOKUP_KEYS, STRIPE_VERSION, StripeClient, StripeConfig, StripeError

TIERS = Path(__file__).resolve().parents[1] / "accounts" / "tiers.json"
SITE = "https://open.alvary.ai"
PRODUCTS = {
    "developer": "open_alvary_pro",
    "small-team": "open_alvary_small_team",
    "team": "open_alvary_team",
}
EVENTS = [
    "checkout.session.completed", "checkout.session.expired",
    "invoice.paid", "invoice.payment_failed", "invoice.finalization_failed", "invoice.voided",
    "invoice.marked_uncollectible",
    "customer.subscription.updated", "customer.subscription.deleted",
    "charge.refunded", "charge.dispute.created",
]  # fmt: skip
DESCRIPTOR = "OPENALVARY"  # on card statements, where the account's own name would be Ruhu's
# Software as a service, business use: Managed Payments sells nothing without an eligible category.
TAX_CODE = "txcd_10103001"
OURS = {**APP, "part": "console"}
BY_HAND = """Set these yourself in Stripe's dashboard; its API does not offer them:
  - Billing, failed payments: up to 4 retries within 1 week, as the paid plan terms say; then cancel the subscription.
  - Billing, recovery emails: send emails when card payments fail.
  - Billing, overdue invoices: nothing; our daily run ends a plan 7 days past due (accounts/billing.py).
  - Managed Payments: on (Settings, Managed Payments), or no one can pay by card.
  - Tax, for annual invoices only: your head office address and default tax category, and a registration wherever you must collect tax."""


class Wrong(RuntimeError):
    """Something in Stripe is not as it should be, and a person must decide."""


def plans() -> dict[str, dict]:
    return {t["id"]: t for t in json.loads(TIERS.read_text()) if t["id"] in PRODUCTS}


def portal_settings(prices: dict[tuple[str, str], str], site: str) -> dict:
    """What an owner may do on Stripe's pages: a larger plan is charged for at once, a smaller one and leaving take
    effect when the period paid for ends (stripe-billing §7.2). Stripe compares prices by the month, and a dearer
    plan starts at once even from yearly to monthly: what is unused is kept as credit (seen in the sandbox)."""
    return {
        "business_profile": {"privacy_policy_url": f"{site}/privacy", "terms_of_service_url": f"{site}/plan-terms"},
        "default_return_url": f"{site}/console/access",
        "metadata": OURS,
        "features": {
            "customer_update": {"enabled": True, "allowed_updates": ["address", "email", "name", "tax_id"]},
            "invoice_history": {"enabled": True},
            "payment_method_update": {"enabled": True},
            "subscription_cancel": {"enabled": True, "mode": "at_period_end"},
            "subscription_update": {
                "enabled": True,
                "default_allowed_updates": ["price"],
                "proration_behavior": "always_invoice",
                "products": [
                    {"product": product, "prices": [prices[(tier, i)] for i in ("month", "year")]}
                    for tier, product in PRODUCTS.items()
                ],
                "schedule_at_period_end": {
                    "conditions": [{"type": "decreasing_item_amount"}, {"type": "shortening_interval"}]
                },
            },
        },
    }  # fmt: skip


class Setup:
    def __init__(self, client: StripeClient, *, apply: bool, site: str = SITE, say=print):
        self.client, self.apply, self.site, self.say = client, apply, site, say
        self.missing = 0

    def _all(self, path: str, params: list[tuple[str, str]] | None = None) -> list[dict]:
        found, after = [], None
        while True:
            page = self.client.get(
                path, [*(params or []), ("limit", "100"), *([("starting_after", after)] if after else [])]
            )
            data = page.get("data") or []
            found += data
            if not page.get("has_more") or not data:
                return found
            after = data[-1]["id"]

    def _lacks(self, what: str) -> bool:
        """Whether to make it now; without --apply it is only told."""
        self.missing += 1
        self.say(f"  {'making ' if self.apply else 'missing'}  {what}")
        return self.apply

    def product(self, tier: str, plan: dict) -> bool:
        try:
            found = self.client.get(f"/products/{PRODUCTS[tier]}")
        except StripeError as error:
            if error.status != 404:
                raise
            if not self._lacks(f"product {plan['name']}"):
                return False
            self.client.post(
                "/products",
                {
                    "id": PRODUCTS[tier],
                    "name": f"OpenAlvary {plan['name']}",
                    "statement_descriptor": DESCRIPTOR,
                    "tax_code": TAX_CODE,
                    "metadata": {**APP, "tier_id": tier},
                },
            )
            return True
        if not found.get("active"):
            raise Wrong(f"The product {plan['name']} is archived in Stripe. Restore it, then run this again.")
        if found.get("statement_descriptor") != DESCRIPTOR:
            raise Wrong(
                f"The product {plan['name']} does not say {DESCRIPTOR} on card statements. Set it in Stripe."
            )
        category = found.get("tax_code")
        if not category:
            if not self._lacks(f"tax category of {plan['name']}"):
                return True
            self.client.post(f"/products/{PRODUCTS[tier]}", {"tax_code": TAX_CODE})
        elif category != TAX_CODE:
            raise Wrong(
                f"The product {plan['name']} has another tax category in Stripe. Nothing was changed."
            )
        self.say(f"  ready    product {plan['name']}")
        return True

    def price(self, tier: str, interval: str, plan: dict) -> str | None:
        lookup, amount = LOOKUP_KEYS[(tier, interval)], plan["listing"]["usd"][interval] * 100
        told = f"price {plan['name']}, ${amount // 100:,} a {interval}"
        found = self.client.get("/prices", [("lookup_keys[]", lookup), ("active", "true")]).get("data") or []
        if found:
            p = found[0]
            right = (
                p.get("unit_amount") == amount
                and p.get("currency") == "usd"
                and (p.get("recurring") or {}).get("interval") == interval
                and (p.get("recurring") or {}).get("interval_count", 1) == 1
                and p.get("tax_behavior") == "exclusive"
                and p.get("product") == PRODUCTS[tier]
            )
            if not right:
                raise Wrong(
                    f"Stripe's {lookup} is not {told}, before tax. Nothing was changed: people may be paying it."
                )
            self.say(f"  ready    {told}")
            return p["id"]
        if not self._lacks(told):
            return None
        return self.client.post(
            "/prices",
            {
                "product": PRODUCTS[tier],
                "lookup_key": lookup,
                "currency": "usd",
                "unit_amount": amount,
                "recurring": {"interval": interval},
                "tax_behavior": "exclusive",
                "metadata": APP,
            },
        )["id"]

    def portal(self, prices: dict[tuple[str, str], str | None]) -> str | None:
        found = next(
            (
                c
                for c in self._all("/billing_portal/configurations", [("active", "true")])
                if (c.get("metadata") or {}).items() >= OURS.items()
            ),
            None,
        )
        if None in prices.values():
            self._lacks("customer portal settings")
            return None
        settings = portal_settings(prices, self.site)
        if found:
            if self.apply:  # its settings are only this script's: set again, so that a change here reaches it
                self.client.post(f"/billing_portal/configurations/{found['id']}", settings)
            self.say("  ready    customer portal settings")
            return found["id"]
        if not self._lacks("customer portal settings"):
            return None
        return self.client.post("/billing_portal/configurations", settings)["id"]

    def webhook(self, *, renew: bool = False) -> str | None:
        """The signing secret when the address is new: Stripe is only sure to tell it then."""
        url = f"{self.site}/console/billing/webhooks/stripe"
        same = [
            e for e in self._all("/webhook_endpoints") if e.get("url") == url and e.get("status") == "enabled"
        ]
        if same and not renew:
            for e in same:
                if e.get("api_version") != STRIPE_VERSION or not set(EVENTS) <= set(
                    e.get("enabled_events") or []
                ):
                    raise Wrong(
                        "Stripe notifies the right address, but with other settings. Run again with"
                        " --new-webhook to replace it."
                    )
            self.say("  ready    notifications to the console")
            return None
        if not self._lacks("notifications to the console"):
            return None
        made = self.client.post(
            "/webhook_endpoints",
            {
                "url": url,
                "enabled_events": EVENTS,
                "api_version": STRIPE_VERSION,
                "description": "OpenAlvary console billing",
                "metadata": APP,
            },
        )
        self.replaced = [e["id"] for e in same]
        return made["secret"]

    def tax(self) -> None:
        status = self.client.get("/tax/settings").get("status")
        places = len(self._all("/tax/registrations", [("status", "active")]))
        if status != "active":
            self.missing += 1
            self.say("  missing  tax settings: Stripe needs your head office address before anyone can pay")
        else:
            self.say(
                f"  ready    tax settings; tax is collected in {places} place{'' if places == 1 else 's'}"
            )

    def run(self, *, new_webhook: bool = False) -> dict[str, str]:
        """The values the service reads and that are known now, by their names in Secret Manager."""
        self.replaced: list[str] = []
        prices: dict[tuple[str, str], str | None] = {}
        for tier, plan in plans().items():
            there = self.product(tier, plan)
            for interval in ("month", "year"):
                prices[(tier, interval)] = self.price(tier, interval, plan) if there else None
        portal, secret = self.portal(prices), self.webhook(renew=new_webhook)
        self.tax()
        known = {"stripe-portal-config-id": portal, "stripe-webhook-secret": secret}
        return {name: value for name, value in known.items() if value}

    def drop_replaced(self) -> None:
        """The address a new one took the place of: turned off once the new one's secret is safe."""
        for endpoint in self.replaced:
            self.client.post(f"/webhook_endpoints/{endpoint}", {"disabled": True})


def save(project: str, name: str, value: str) -> None:
    """Into Secret Manager through standard input: never on a command line, where others could read it."""
    done = subprocess.run(
        ["gcloud", "secrets", "versions", "add", name, f"--project={project}", "--data-file=-", "--quiet"],
        input=value.encode(),
        capture_output=True,
    )
    if done.returncode:
        raise Wrong(f"{name} was not saved in {project}: is gcloud signed in, and does the secret exist yet?")
    print(f"  saved    {name}")


def holds_a_value(project: str, name: str) -> bool:
    asked = [
        "gcloud",
        "secrets",
        "versions",
        "describe",
        "latest",
        f"--secret={name}",
        f"--project={project}",
    ]
    return subprocess.run(asked, capture_output=True).returncode == 0


def key(
    keychain: str | None, asked_as: str = "Stripe secret key", variable: str | None = "STRIPE_SECRET_KEY"
) -> str:
    if keychain:
        asked = ["security", "find-generic-password", "-s", keychain, "-w"]
        found = subprocess.run(asked, capture_output=True, text=True).stdout
    else:
        found = (os.getenv(variable) if variable else None) or getpass.getpass(f"{asked_as} (not shown): ")
    found = found.strip()
    if not found.startswith(("sk_test_", "sk_live_", "rk_test_", "rk_live_")):
        raise Wrong("That is not a Stripe secret key: it starts with sk_ or rk_.")
    return found


def service_key(keychain: str | None, *, live: bool) -> str:
    """The restricted key the service runs with, tried on what every purchase begins with: reading a price."""
    found = key(keychain, "The service's restricted key", None)
    if not found.startswith("rk_live_" if live else "rk_test_"):
        raise Wrong("The service's key must be a restricted one (rk_...), of the same mode as the first.")
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--apply", action="store_true", help="make what is missing")
    parser.add_argument("--live", action="store_true", help="the key is a live one: real customers and money")
    parser.add_argument("--keychain", metavar="NAME", help="read the key from this Mac's keychain")
    parser.add_argument(
        "--save-to", metavar="PROJECT", help="put the values in this project's Secret Manager"
    )
    parser.add_argument("--service-keychain", metavar="NAME", help="read the service's key from the keychain")
    parser.add_argument("--new-webhook", action="store_true", help="replace the address Stripe notifies")
    parser.add_argument("--site", default=SITE)
    a = parser.parse_args(argv)
    try:
        if a.save_to and not a.apply:
            raise Wrong("--save-to goes with --apply.")
        secret = key(a.keychain)
        live = "_live_" in secret[:8]
        if live != a.live:
            raise Wrong(
                "This is a live key: add --live if you mean real customers and money."
                if live
                else "This is a test key, and --live was given."
            )
        if a.save_to:
            # Before anything is made: a webhook's secret that could not be kept would be lost.
            for name in ("stripe-secret-key", "stripe-webhook-secret", "stripe-portal-config-id"):
                asked = ["gcloud", "secrets", "describe", name, f"--project={a.save_to}"]
                if subprocess.run(asked, capture_output=True).returncode:
                    raise Wrong(f"{a.save_to} has no secret named {name} yet, or gcloud is not signed in.")
            restricted = service_key(a.service_keychain, live=live)
        print(f"Stripe, {'LIVE' if live else 'test'} mode, for {a.site}")
        setup = Setup(StripeClient(StripeConfig(secret)), apply=a.apply, site=a.site.rstrip("/"))
        known = setup.run(new_webhook=a.new_webhook)
        if a.save_to:
            StripeClient(StripeConfig(restricted)).price("team", "month")
            for name, value in {"stripe-secret-key": restricted, **known}.items():
                save(a.save_to, name, value)
            setup.drop_replaced()
            if "stripe-webhook-secret" not in known and not holds_a_value(a.save_to, "stripe-webhook-secret"):
                raise Wrong(
                    "Stripe already notifies the console, but its secret is not saved. Add --new-webhook."
                )
        elif "stripe-webhook-secret" in known:
            print(
                "  The notifications' signing secret was not saved. In Stripe's dashboard it is under Webhooks."
            )
    except StripeError as error:
        print(f"Stripe refused or could not be reached ({error.status}, {error.code}).", file=sys.stderr)
        return 1
    except Wrong as error:
        print(error, file=sys.stderr)
        return 1
    print(BY_HAND)
    return 0


if __name__ == "__main__":
    sys.exit(main())
