"""Account email (ACS-07): messages say what happened and what to do; sending never blocks a change."""

import json
from datetime import date

import httpx
import pytest

from accounts import mail


def recorder(statuses):
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(statuses.pop(0) if statuses else 200, json={"id": "x"})

    return sent, httpx.Client(transport=httpx.MockTransport(handler))


def test_messages_are_sent_through_resend_with_our_sender_and_reply_address(monkeypatch):
    monkeypatch.setattr(mail.time, "sleep", lambda s: None)
    sent, client = recorder([])
    mailer = mail.Mailer("re_test", "Open Alvary <no-reply@ruhu.ai>", "hello@ruhu.ai", client=client)
    message = mail.invitation(
        "guest@example.org", "Legal Clinic", "Amina Uwase", "developer", "https://open.alvary.ai"
    )
    assert mailer.send(message)
    [body] = sent
    assert body["to"] == ["guest@example.org"] and body["reply_to"] == "hello@ruhu.ai"
    assert body["from"] == "Open Alvary <no-reply@ruhu.ai>"
    assert (
        "Amina Uwase invited you to join Legal Clinic" in body["text"] and "expires in 7 days" in body["text"]
    )
    assert "<p>" in body["html"] and "<script" not in mail.html("<script>x</script>")


def test_failures_are_retried_only_when_a_retry_can_help(monkeypatch):
    monkeypatch.setattr(mail.time, "sleep", lambda s: None)
    sent, client = recorder([500, 502, 200])
    mailer = mail.Mailer("re_test", "a@b.c", "r@b.c", client=client)
    assert mailer.send(mail.request_received("a@example.org", "Org", "https://x")) and len(sent) == 3
    sent, client = recorder([422])
    assert not mail.Mailer("re_test", "a@b.c", "r@b.c", client=client).send(
        mail.request_received("a@example.org", "Org", "https://x")
    )
    assert len(sent) == 1


def test_a_delivery_says_what_is_known_of_it_and_carries_its_key(monkeypatch):
    """What the digest worker decides on (M11a): taken, not taken, or not known."""
    monkeypatch.setattr(mail.time, "sleep", lambda s: None)
    message = mail.request_received("a@example.org", "Org", "https://x")
    keys = []

    def mailer(statuses, fail=False):
        def handler(request):
            keys.append(request.headers.get("Idempotency-Key"))
            if fail:
                raise httpx.ConnectTimeout("no answer")
            return httpx.Response(statuses.pop(0), json={"id": "x"})

        return mail.Mailer(
            "re_test", "a@b.c", "r@b.c", client=httpx.Client(transport=httpx.MockTransport(handler))
        )

    assert mailer([200]).deliver(message, idempotency_key="digest/dig_1") == "accepted"
    assert keys == ["digest/dig_1"]
    assert mailer([422]).deliver(message) == "refused" and keys[-1] is None
    # A failure on their side, a timeout, too many requests, or the key still in use: it may have arrived.
    for statuses in ([500, 502, 503], [429, 429, 429], [409, 409, 409]):
        keys.clear()
        assert mailer(statuses).deliver(message, idempotency_key="k") == "unknown" and keys == ["k"] * 3
    assert mailer([], fail=True).deliver(message) == "unknown"
    assert mailer([500, 200]).deliver(message) == "accepted"
    assert mail.Mailer(None, "a@b.c", "r@b.c").deliver(message) == "refused"
    # The caller is asked before every attempt, and its no ends the delivery with nothing more sent.
    asked, keys[:] = [], []
    answer = mailer([500, 500, 200]).deliver(message, before_send=lambda: asked.append(1) or len(asked) < 2)
    assert answer == "stopped" and len(asked) == 2 and len(keys) == 1
    asked.clear()
    assert mailer([200]).deliver(message, before_send=lambda: bool(asked.append(1))) == "stopped"
    assert not mailer([500, 500, 500]).send(message)  # send() is true only for a message taken


def test_without_a_key_nothing_is_sent():
    sent, client = recorder([])
    assert not mail.Mailer(None, "a@b.c", "r@b.c", client=client).send(
        mail.access_granted("a@example.org", "Org", None, "https://x")
    )
    assert sent == []


def test_decisions_say_what_to_do_next():
    declined = mail.access_declined(
        "a@example.org", "Org", "Not enough detail", "14 November 2026", "https://x"
    )
    assert "Reason: Not enough detail" in declined.text and "after 14 November 2026" in declined.text
    granted = mail.access_granted("a@example.org", "Org", "14 January 2027", "https://x")
    assert "until 14 January 2027" in granted.text and "create an API key" in granted.text
    changed = mail.sign_in_changed("a@example.org", True, "google", "https://x")
    assert changed.subject == "A sign-in method was added" and "Google was added" in changed.text


def test_new_terms_say_when_they_take_effect_and_what_counts_as_accepting():
    notice = mail.terms_notice(
        "a@example.org", "2026-10-22", date(2026, 11, 21), "- One change.", "https://x"
    )
    assert notice.subject == "Open Alvary's terms change on 21 November 2026"
    assert "- One change." in notice.text and "https://x/acceptable-use" in notice.text
    assert "after 21 November 2026 counts as accepting" in notice.text


def test_a_name_goes_into_mail_on_one_line_short_and_never_as_a_link():
    message = mail.invitation(
        "g@example.org", "Legal\r\nClinic\u202e\u200b", "Amina\nUwase", "viewer", "https://x"
    )
    assert message.subject == "You're invited to Legal Clinic on Open Alvary"
    assert "Amina Uwase invited you to join Legal Clinic on Open Alvary" in message.text
    long = mail.request_received("g@example.org", "Clinic " * 30, "https://x")
    assert "Clinic Clinic" in long.text and "Clinic " * 16 not in long.text and "…" in long.text


@pytest.mark.parametrize(
    "name",
    [
        "Go to https://evil.example now",
        "evil.example",
        "Visit evil.example/refund",
        "www.evil.example",
        "Write to help@evil.example",
        "http:/evil",
        "evil\u3002example",  # an ideographic full stop
        "evil\uff0eexample",  # a full-width one
        "evil\u200b.example",  # a character that shows nothing, in the way
        "   ",
    ],
)
def test_a_name_that_could_be_a_link_or_nothing_gives_way_to_plain_words(name):
    invited = mail.invitation("g@example.org", name, name, "viewer", "https://x")
    assert invited.subject == "You're invited to an organisation on Open Alvary"
    assert "Someone invited you to join an organisation on Open Alvary as viewer" in invited.text
    for message in (
        mail.request_received("g@example.org", name, "https://x"),
        mail.request_for_operator("o@example.org", name, False, "https://x"),
        mail.access_granted("g@example.org", name, None, "https://x"),
        mail.access_declined("g@example.org", name, "Reason", "soon", "https://x"),
        mail.more_information("g@example.org", name, "Question", "https://x"),
        mail.access_revoked("g@example.org", name, "https://x"),
        mail.watches_paused("g@example.org", name, 2, "https://x"),
        mail.webhook_stopped(
            "g@example.org", name, "https://h.example.org/x", "paused", "failed", "https://x"
        ),
        mail.account_deleted("g@example.org", [name], "https://x"),
    ):
        assert "evil" not in message.subject + message.text


def test_names_that_are_only_names_are_left_alone():
    for name in (
        "Legal Clinic",
        "St. Mary's Law Centre",
        "U.S.A. Research Ltd.",
        "Université de Kigali",
        "O'Neil & Co",
    ):
        assert name in mail.access_granted("g@example.org", name, None, "https://x").text
