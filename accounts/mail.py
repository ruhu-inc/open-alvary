"""Account email (ACS-07, MAC-04, MAC-08): invitations, access requests and decisions, sign-in changes,
new terms.

Sent through Resend's HTTP API from Ruhu, Inc.'s verified domain (ALVARY_MAIL_FROM, by default
"Open Alvary <no-reply@ruhu.ai>"), with RESEND_API_KEY from Secret Manager. Without a
key, messages are only logged (local trials, tests). Mail never decides an outcome: the change is
already committed, a failed send is logged and retried a few times, and nothing waits for it, so
delivery timing cannot reveal whether an address has an account (ACS-02).
"""

import logging
import os
import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from html import escape

import httpx

log = logging.getLogger("open_alvary.mail")
RESEND = "https://api.resend.com/emails"
NAME_SHOWN = 80
LOOKS_LIKE_A_LINK = re.compile(r":/|www\.|@|\w\.\w{2,}", re.IGNORECASE)


@dataclass(frozen=True)
class Message:
    to: str
    subject: str
    text: str  # the message; the HTML version is built from it
    headers: tuple[tuple[str, str], ...] = ()  # for example List-Unsubscribe (RFC 8058)


class Allowance:
    """How many may go in an hour from this instance, so a burst of sign-ups cannot use up what the mail
    service allows us for sign-in codes and notices. What it holds back is still on the Access page."""

    def __init__(self, per_hour: int, clock=time.monotonic):
        self.per_hour, self.clock = per_hour, clock
        self.started, self.used = clock(), 0

    def take(self) -> bool:
        if self.clock() - self.started >= 3600:
            self.started, self.used = self.clock(), 0
        self.used += 1
        return self.used <= self.per_hour


class Mailer:
    def __init__(self, api_key: str | None, sender: str, reply_to: str, client: httpx.Client | None = None):
        self.api_key, self.sender, self.reply_to = api_key, sender, reply_to
        self.http = client or httpx.Client(timeout=15)

    @classmethod
    def from_environment(cls) -> "Mailer":
        return cls(
            os.getenv("RESEND_API_KEY") or None,
            os.getenv("ALVARY_MAIL_FROM", "Open Alvary <no-reply@ruhu.ai>"),
            os.getenv("ALVARY_MAIL_REPLY_TO", "hello@ruhu.ai"),
        )

    def send(self, message: Message, *, before_send: Callable[[], bool] | None = None) -> bool:
        return self.deliver(message, before_send=before_send) == "accepted"

    def deliver(
        self,
        message: Message,
        *,
        before_send: Callable[[], bool] | None = None,
        idempotency_key: str | None = None,
    ) -> str:
        """Hand a message to the provider and say what is known of it: ``accepted``; ``refused`` (it was
        not taken, and trying again would not help); ``unknown`` (it may or may not have been taken: a
        timeout, a failure on their side, or a request under the same key still in flight); or
        ``stopped`` (``before_send`` said no before an attempt). ``before_send`` is asked before every
        attempt, each retry included. With ``idempotency_key`` the provider takes the same message once
        however often it is sent under that key, for as long as it keeps the key."""
        if not self.api_key:
            log.info("mail not sent (no RESEND_API_KEY): %s", message.subject)
            return "refused"
        body = {
            "from": self.sender,
            "to": [message.to],
            "reply_to": self.reply_to,
            "subject": message.subject,
            "text": message.text,
            "html": html(message.text),
        }
        if message.headers:
            body["headers"] = dict(message.headers)
        headers = {"Authorization": f"Bearer {self.api_key}"}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        for wait in (1, 4, 0):
            if before_send is not None and not before_send():
                return "stopped"
            try:
                answer = self.http.post(RESEND, json=body, headers=headers)
                if answer.status_code < 300:
                    return "accepted"
                # 409: the key is in use by a request that has not finished, or was used for other words.
                if answer.status_code < 500 and answer.status_code not in (409, 429):
                    log.warning("mail not delivered: %s", message.subject)  # never the address or the content
                    return "refused"  # a refusal that a retry cannot fix
            except httpx.HTTPError:
                pass
            if wait:
                time.sleep(wait)
        log.warning("mail not delivered: %s", message.subject)
        return "unknown"


def html(text: str) -> str:
    paragraphs = "".join(f"<p>{escape(p).replace(chr(10), '<br>')}</p>" for p in text.strip().split("\n\n"))
    return (
        '<div style="font-family:Helvetica,Arial,sans-serif;font-size:15px;line-height:1.55;color:#22372f;'
        f'max-width:560px">{paragraphs}</div>'
    )


SIGN_OFF = "Open Alvary\nOperated by Ruhu, Inc. · https://open.alvary.ai"


def _name(value: str | None, otherwise: str) -> str:
    """A name an account chose, as it may appear in mail: printable, on one line and short, or plain
    words instead if it is empty or anything a mail program could turn into a link."""
    line = " ".join("".join(c for c in value or "" if c.isprintable() or c.isspace()).split())
    plain = unicodedata.normalize("NFKC", line).replace("。", ".")
    if not line or LOOKS_LIKE_A_LINK.search(plain):
        return otherwise
    return line if len(line) <= NAME_SHOWN else line[: NAME_SHOWN - 1].rstrip() + "…"


def invitation(to: str, organisation: str, inviter: str, role: str, base: str) -> Message:
    organisation = _name(organisation, "an organisation")
    return Message(
        to,
        f"You're invited to {organisation} on Open Alvary",
        f"{_name(inviter, 'Someone')} invited you to join {organisation} on Open Alvary as {role}.\n\n"
        f"To accept, sign in at {base}/console with this email address ({to}). The invitation is on the "
        "overview page and expires in 7 days.\n\n"
        "If you weren't expecting this, you can ignore it. Open Alvary doesn't check the names people give "
        "themselves or their organisations.\n\n" + SIGN_OFF,
    )


def request_received(to: str, organisation: str, base: str, plan: str | None = None) -> Message:
    asked = f"the {plan} plan" if plan else "more access to the Open Alvary API and MCP"
    return Message(
        to,
        "We received your Open Alvary request",
        f"Thank you. We received the request for {_name(organisation, 'your organisation')} to move to "
        f"{asked}.\n\n"
        f"We'll email you when it's decided, or if we need more information. You can follow it under Plan "
        f"and limits at {base}/console/access.\n\n"
        "If this wasn't you, you can ignore this email.\n\n" + SIGN_OFF,
    )


def request_for_operator(
    to: str, organisation: str, reduced: bool, base: str, plan: str | None = None
) -> Message:
    kind = (f"the {plan} plan" if plan else "more access") + (", free or reduced" if reduced else "")
    organisation = _name(organisation, "An organisation")
    return Message(
        to,
        f"New Open Alvary access request: {organisation}",
        f"{organisation} asked for {kind}. List open requests with:\n\n"
        "python -m accounts.operator --operator <you> requests\n\n" + SIGN_OFF,
    )


def registration_for_operator(to: str, kind: str, country: str | None) -> Message:
    """Its type and country only, chosen from lists: no name or address goes through the mail service."""
    return Message(
        to,
        "New Open Alvary registration",
        f"A new organisation registered.\n\nType: {kind.replace('_', ' ')}\n"
        f"Country: {country.upper() if country else 'not given'}\n\n"
        "Who it is and who owns it are on the Access page of the review workbench.\n\n" + SIGN_OFF,
    )


def access_granted(to: str, organisation: str, until: str | None, base: str) -> Message:
    period = f" until {until}" if until else ""
    return Message(
        to,
        f"Access granted for {_name(organisation, 'your organisation')}",
        f"{_name(organisation, 'Your organisation')} now has access to the Open Alvary API and MCP{period}.\n\n"
        f"Next: create an API key or connect Claude, "
        f"ChatGPT or Codex at {base}/console.\n\n" + SIGN_OFF,
    )


def access_declined(to: str, organisation: str, reason: str, renewable: str, base: str) -> Message:
    organisation = _name(organisation, "your organisation")
    return Message(
        to,
        f"Your Open Alvary access request for {organisation}",
        f"We can't grant access for {organisation} at this time.\n\nReason: {reason}\n\n"
        f"You can ask again after {renewable}, or sooner if you have new information, at "
        f"{base}/console/access.\n\n" + SIGN_OFF,
    )


def more_information(to: str, organisation: str, question: str, base: str) -> Message:
    organisation = _name(organisation, "your organisation")
    return Message(
        to,
        f"We need more information: {organisation}",
        f"To decide on the access request for {organisation}, we need more information:\n\n{question}\n\n"
        f"Reply to this email or update the request at {base}/console/access.\n\n" + SIGN_OFF,
    )


def access_revoked(to: str, organisation: str, base: str) -> Message:
    return Message(
        to,
        f"Access ended for {_name(organisation, 'your organisation')}",
        f"{_name(organisation, 'Your organisation')}'s access to the Open Alvary API and MCP has ended. Keys and connected apps are "
        f"kept, and work again if access is granted later.\n\nQuestions or an appeal: reply to this email. "
        f"Details at {base}/console/access.\n\n" + SIGN_OFF,
    )


def terms_notice(to: str, version: str, effective, changes: str, base: str) -> Message:
    """New terms, emailed to each organisation's owners at least 30 days ahead (terms, "Changes")."""
    when = f"{effective.day} {effective:%B %Y}"
    return Message(
        to,
        f"Open Alvary's terms change on {when}",
        f"We have published version {version} of the Open Alvary terms of service, acceptable use policy "
        f"and privacy notice. It takes effect on {when}.\n\nWhat changes:\n\n{changes}\n\n"
        f"Read them at {base}/terms, {base}/acceptable-use and {base}/privacy. Using your organisation's "
        f"keys or connected apps after {when} counts as accepting them, and the console asks you to accept "
        "them at your next sign-in. If you don't accept them, you can close your account in the console.\n\n"
        "You receive this because you own an organisation on Open Alvary. Questions: reply to this email.\n\n"
        + SIGN_OFF,
    )


def sign_in_changed(to: str, added: bool, method: str, base: str) -> Message:
    what = {"google": "Google", "email": "Email code"}.get(method, method)
    change = "added to" if added else "removed from"
    return Message(
        to,
        f"A sign-in method was {'added' if added else 'removed'}",
        f"{what} was {change} your Open Alvary account.\n\nIf this wasn't you, sign in at {base}/console, "
        "review Security, sign out everywhere, and tell us by replying to this email.\n\n" + SIGN_OFF,
    )


def digest(
    to: str,
    cadence: str,
    groups: list[tuple[str, list[dict], str | None]],
    extra: int,
    base: str,
    stop_all: str,
) -> Message:
    """A watch digest: per watch, each change's label, title, date, summary and link. No full text,
    no tracking. ``groups`` holds (watch name, events, link to stop this watch's email)."""
    count = sum(len(events) for _, events, _ in groups) + extra
    noun = "change" if count == 1 else "changes"
    subject = f"Open Alvary: {count} {noun} for your monitors" + (" this week" if cadence == "weekly" else "")
    parts = [f"Here is what changed in the catalogue for your monitors ({cadence} digest)."]
    for name, events, stop in groups:
        lines = [name]
        for e in events:
            # A record no longer public, named by its IDs only, is named by its ID.
            work = e.get("work") or {}
            title = (
                work.get("title") or work.get("id") or (e.get("jurisdiction") or {}).get("name") or "A record"
            )
            lines.append(
                f"- {LABELS.get(e['event_type'], e['event_type'])}: {title} ({e['committed_at'][:10]})"
            )
            lines.append(f"  {e['summary']}")
            if (e.get("work") or {}).get("url"):
                lines.append(f"  {e['work']['url']}")
            if e.get("also_matched"):
                lines.append(f"  Also matched: {', '.join(e['also_matched'])}")
        if stop:
            lines.append(f"Stop emails for this monitor: {stop}")
        parts.append("\n".join(lines))
    if extra:
        parts.append(f"And {extra} more in your inbox.")
    parts.append(
        f"See everything in your inbox: {base}/console/monitor\n"
        "These are changes to what Open Alvary holds, not every change in a country's law."
    )
    parts.append(f"Stop all digest emails: {stop_all}")
    return Message(
        to,
        subject,
        "\n\n".join(parts) + "\n\n" + SIGN_OFF,
        (("List-Unsubscribe", f"<{stop_all}>"), ("List-Unsubscribe-Post", "List-Unsubscribe=One-Click")),
    )


def nothing_matched(to: str, cadence: str, base: str, stop_all: str) -> Message:
    """The status email a person asked for: their monitors were compared, and nothing matched."""
    span = "week" if cadence == "weekly" else "day"
    return Message(
        to,
        f"Open Alvary: no changes matched your monitors this {span}",
        f"Your monitors ran, and no recorded change matched them this {span}. Some sources may be delayed, "
        "missing, or unreviewed, so this does not mean that no law changed.\n\n"
        f"See your monitors, or stop these messages under Email settings: {base}/console/monitor\n\n"
        f"Stop all monitor emails: {stop_all}\n\n" + SIGN_OFF,
        (("List-Unsubscribe", f"<{stop_all}>"), ("List-Unsubscribe-Post", "List-Unsubscribe=One-Click")),
    )


def watches_paused(to: str, organisation: str, count: int, base: str) -> Message:
    noun = "monitor was" if count == 1 else "monitors were"
    return Message(
        to,
        f"{count} {noun} paused for {_name(organisation, 'your organisation')}",
        f"{_name(organisation, 'Your organisation')}'s plan includes fewer monitors than it has, so {count} {noun} paused, newest first. "
        f"Nothing was deleted. Resume them after removing others, or see Plan and limits at "
        f"{base}/console/access.\n\n" + SIGN_OFF,
    )


def account_deleted(to: str, organisations: list[str], base: str) -> Message:
    names = ", ".join(_name(o, "an organisation") for o in organisations)
    deleted = (
        f" These organisations, where you were the only member, were deleted with it: {names}."
        if organisations
        else ""
    )
    return Message(
        to,
        "Your Open Alvary account was deleted",
        "Your Open Alvary account was deleted. Your keys and connected apps stopped working at once, and"
        f" your monitors and email settings were removed.{deleted}\n\n"
        "Your profile and sign-in details are removed completely within 30 days. Entries in your former"
        " organisations' audit logs stay, without your name.\n\n"
        f"If you didn't do this, reply to this email at once.\n\n" + SIGN_OFF,
    )


def webhook_stopped(to: str, organisation: str, url: str, state: str, why: str, base: str) -> Message:
    action = "disabled" if state == "disabled" else "paused"
    return Message(
        to,
        f"A webhook endpoint was {action} for {_name(organisation, 'your organisation')}",
        f"The webhook endpoint {url} {why}, so Open Alvary {action} it. Matches are kept in the console "
        f"inbox. Fix the endpoint, then verify it again under Webhooks at {base}/console/webhooks.\n\n"
        + SIGN_OFF,
    )


def seats_over_limit(to: str, organisation: str, members: int, seats: int, until, base: str) -> Message:
    """To each owner of an organisation with more members than its plan's seats (teams-and-seats §5.3)."""
    when = f"{until.day} {until:%B %Y}"
    organisation = _name(organisation, "your organisation")
    plural = "seat" if seats == 1 else "seats"
    return Message(
        to,
        f"{organisation} has more members than its plan allows",
        f"{organisation} has {members} members, and its plan includes {seats} {plural}. Nothing changes"
        f" until {when}. After that, members' own API keys and connected apps stop working, except those of"
        " the owner who joined first; service keys keep working. Nobody is removed.\n\n"
        f"To keep everyone working, remove members or change the plan under Plan and limits at"
        f" {base}/console/access.\n\n" + SIGN_OFF,
    )


def billing_alert(to: str, what: str, details: dict) -> Message:
    """To the operator, when a Stripe event or the reconciliation needs a person to look. Stripe's IDs and
    the outcome only: no name, address or amount goes through the mail service."""
    lines = "\n".join(f"{key}: {value}" for key, value in sorted(details.items()) if value is not None)
    return Message(
        to,
        f"Open Alvary billing needs a look: {what.replace('_', ' ')}",
        f"Stripe billing recorded something to check.\n\n{lines}\n\n"
        "Look the subscription up in the Stripe dashboard; refunds and cancellations are made there.\n\n"
        + SIGN_OFF,
    )


LABELS = {
    "catalogue_added": "Added",
    "metadata_corrected": "Corrected",
    "text_version_published": "Text published",
    "legal_effect_recorded": "Legal effect",
    "withdrawal": "Withdrawn",
    "coverage_changed": "Coverage",
    "membership_recorded": "Membership",
    "suspension_recorded": "Suspension",
    "treatment_recorded": "Treatment",
    "rights_changed": "Rights",
}
