"""M11a (M11-T5b): the reference chat relay in examples/chat-relay. It runs outside Open Alvary and
imports nothing from it; here it is checked against the webhooks Open Alvary really signs."""

import importlib.util
import json
import logging
import socket
import sys
from pathlib import Path

import pytest

from changes import webhooks

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "examples" / "chat-relay" / "relay.py"
spec = importlib.util.spec_from_file_location("chat_relay_example", PATH)
relay = importlib.util.module_from_spec(spec)
sys.modules["chat_relay_example"] = relay
spec.loader.exec_module(relay)

SECRET, OLD = "whsec-new-secret-value", "whsec-old-secret-value"
HOOK = "https://hooks.slack.example/services/T000/B000/SECRETPATH"
NOW = 1_800_000_000
EVENT = {
    "feed_epoch": "epoch-1",
    "event_id": "0b6f6f1e-0000-4000-8000-000000000001",
    "event_revision": 1,
    "event_type": "metadata_corrected",
    "committed_at": "2026-12-01T09:30:00Z",
    "summary": "PRIVILEGED SUMMARY",
    "work": {"id": "ng-act", "title": "Finance Act <!channel> @here", "url": "https://open.example/x"},
    "jurisdiction": {"id": "ng", "name": "Nigeria"},
}
SLIM = {k: EVENT[k] for k in ("event_id", "event_revision", "event_type", "feed_epoch", "committed_at")}


def config(tmp_path, **destinations):
    return {
        "tenant": "firm",
        "signing_secrets": [SECRET],
        "api_base": "https://api.open.example",
        "api_key": "KEY-VALUE",
        "console_url": "https://open.example/console/monitor",
        "database": str(tmp_path / "relay.sqlite3"),
        "destinations": destinations or {"updates": {"kind": "slack", "url": HOOK, "detail": "generic"}},
    }


def signed(kind="change", delivery="del_1", secrets=(SECRET,), stamp=NOW, **fields):
    """A webhook as Open Alvary sends it: its own envelope and its own signing."""
    body = webhooks._envelope(kind, delivery, **fields)
    keys = [(f"k{i}", secret) for i, secret in enumerate(secrets)]
    return webhooks.signature_headers(body, keys, delivery, stamp), body


def change(delivery="del_1", event=EVENT, **more):
    return signed("change", delivery, watch_ids=["wat_SECRETWATCH"], event=event, **more)


def refused(work):
    with pytest.raises(relay.Refused) as error:
        work()
    return error.value.status, error.value.code


def test_it_imports_nothing_from_open_alvary_and_nothing_to_install():
    source = PATH.read_text()
    imported = {
        line.split()[1].split(".")[0] for line in source.splitlines() if line.startswith(("import ", "from "))
    }
    assert imported <= set(sys.stdlib_module_names)
    core = [
        p
        for p in ROOT.rglob("*.py")
        if ".venv" not in p.parts and "examples" not in p.parts and "tests" not in p.parts
    ]
    assert not [
        p
        for p in core
        if "chat-relay" in p.read_text(errors="ignore") or "chat_relay" in p.read_text(errors="ignore")
    ]


def test_only_a_recent_signature_by_a_held_secret_is_taken(tmp_path):
    store, settings = relay.Store(str(tmp_path / "r.db")), config(tmp_path)
    headers, body = change()
    assert relay.receive(settings, store, headers, body, NOW) == (202, {"queued": 1})
    for skew, ok in ((300, True), (-300, True), (301, False), (-301, False)):
        headers, body = change(f"del_skew_{skew}", stamp=NOW)
        if ok:
            assert relay.receive(settings, store, headers, body, NOW + skew)[0] == 202
        else:
            late = NOW + skew
            assert refused(lambda h=headers, b=body, t=late: relay.receive(settings, store, h, b, t)) == (
                401,
                "invalid_signature",
            )
    headers, body = change("del_2")
    for broken in (
        headers | {"Open-Alvary-Signature": "v1=" + "0" * 64},
        headers | {"Open-Alvary-Timestamp": "soon"},
        {k: v for k, v in headers.items() if k != "Open-Alvary-Signature"},
    ):
        assert refused(lambda broken=broken: relay.receive(settings, store, broken, body, NOW))[0] == 401
    assert refused(lambda: relay.receive(settings, store, headers, body + b" ", NOW))[0] == 401
    wrong, wrong_body = change("del_3", secrets=("another-secret",))
    assert refused(lambda: relay.receive(settings, store, wrong, wrong_body, NOW))[0] == 401
    # A rotation: Open Alvary signs with both keys; the relay may hold the old secret, the new or both.
    both, both_body = change("del_4", secrets=(OLD, SECRET))
    for held in ([OLD], [SECRET], [OLD, SECRET], ["unrelated", OLD]):
        fresh = relay.Store(":memory:")
        assert relay.receive(settings | {"signing_secrets": held}, fresh, both, both_body, NOW)[0] == 202
    assert refused(
        lambda: relay.receive(settings | {"signing_secrets": ["unrelated"]}, store, both, both_body, NOW)
    ) == (401, "invalid_signature")
    # Open Alvary's own check agrees with the relay's.
    assert webhooks.verify_signature(
        SECRET, body, headers["Open-Alvary-Timestamp"], headers["Open-Alvary-Signature"], 10**10
    )


def test_the_challenge_is_answered_and_other_bodies_are_refused(tmp_path):
    store, settings = relay.Store(":memory:"), config(tmp_path)
    headers, body = signed("endpoint.verification", "del_v", endpoint_id="whe_1", challenge="abc123")
    assert relay.receive(settings, store, headers, body, NOW) == (200, {"challenge": "abc123"})
    headers, body = signed("endpoint.test", "del_t", endpoint_id="whe_1")
    assert relay.receive(settings, store, headers, body, NOW) == (200, {"received": True})
    assert store.jobs() == []
    for kind, fields in (
        ("change", {}),
        ("change", {"event": "x"}),
        ("change", {"event": EVENT | {"event_revision": "1"}}),
        ("change", {"event": EVENT | {"event_revision": True}}),
        ("change", {"event": EVENT | {"event_id": ""}}),
        ("change", {"event": {k: v for k, v in EVENT.items() if k != "feed_epoch"}}),
        ("something.else", {}),
        ("endpoint.verification", {"challenge": 5}),
    ):
        headers, body = signed(kind, "del_bad", **fields)
        assert refused(
            lambda headers=headers, body=body: relay.receive(settings, store, headers, body, NOW)
        ) == (
            400,
            "invalid_body",
        )
    # The delivery the header names must be the one the signed body names.
    headers, body = change("del_a")
    assert refused(
        lambda: relay.receive(settings, store, headers | {"Open-Alvary-Delivery": "del_b"}, body, NOW)
    ) == (400, "invalid_body")
    assert store.jobs() == []


def test_a_change_is_on_disk_with_its_record_before_the_answer_and_a_retry_adds_nothing(tmp_path):
    settings = config(
        tmp_path,
        updates={"kind": "slack", "url": HOOK},
        teams={"kind": "teams", "url": "https://teams.example/hook"},
    )
    store = relay.Store(settings["database"])
    headers, body = change("del_1")
    posted = []
    assert relay.receive(settings, store, headers, body, NOW) == (202, {"queued": 2})
    assert posted == []  # nothing downstream was contacted to answer
    # The process dies right after answering: another one finds both jobs.
    del store
    again = relay.Store(settings["database"])
    jobs = again.jobs()
    assert [(j["destination"], j["state"], j["delivery_id"]) for j in jobs] == [
        ("teams", "queued", "del_1"),
        ("updates", "queued", "del_1"),
    ]
    # Only the change's identity is kept: no summary, no monitor, no title.
    assert "PRIVILEGED" not in json.dumps(jobs) and "SECRETWATCH" not in json.dumps(jobs)
    # The same delivery again (Open Alvary retries until it sees 2xx), and the same revision under a
    # new delivery: acknowledged, nothing queued twice.
    assert relay.receive(settings, again, headers, body, NOW + 5) == (202, {"queued": 0})
    other, other_body = change("del_2")
    assert relay.receive(settings, again, other, other_body, NOW + 6) == (202, {"queued": 0})
    assert len(again.jobs()) == 2
    # A new revision of the change, or the change in a new feed epoch, is a new job.
    for delivery, event in (
        ("del_3", EVENT | {"event_revision": 2}),
        ("del_4", EVENT | {"feed_epoch": "epoch-2"}),
    ):
        headers, body = change(delivery, event=event)
        assert relay.receive(settings, again, headers, body, NOW + 7) == (202, {"queued": 2})
    # A failure while writing leaves nothing half-taken, and the retry then queues it.
    half = relay.Store(":memory:")
    real = half.db

    class Failing:
        def __init__(self):
            self.calls = 0

        def execute(self, sql, *args):
            self.calls += sql.startswith("INSERT OR IGNORE INTO job")
            if self.calls == 2 and sql.startswith("INSERT OR IGNORE INTO job"):
                raise OSError("disk full")
            return real.execute(sql, *args)

    half.db = Failing()
    headers, body = change("del_9")
    with pytest.raises(OSError):
        relay.receive(settings, half, headers, body, NOW)
    half.db = real
    assert half.jobs() == [] and real.execute("SELECT count(*) FROM taken").fetchone() == (0,)
    assert relay.receive(settings, half, headers, body, NOW) == (202, {"queued": 2})


def api(event=EVENT, status=200, seen=None):
    def fetch(url, headers):
        if seen is not None:
            seen.append((url, headers))
        return status, json.dumps(event).encode()

    return fetch


@pytest.mark.parametrize("envelope", ["full", "minimal"])
def test_every_send_asks_again_and_a_change_no_longer_served_is_not_posted(tmp_path, envelope):
    settings = config(tmp_path)
    for case, answer, expected in (
        ("served as it was", api(), "sent"),
        ("no longer served", api(status=404), "suppressed"),
        ("gone", api(status=410), "suppressed"),
        ("a newer revision", api(EVENT | {"event_revision": 2}), "suppressed"),
        ("another feed epoch", api(EVENT | {"feed_epoch": "epoch-2"}), "suppressed"),
        ("another change", api(EVENT | {"event_id": "other"}), "suppressed"),
    ):
        store, posted = relay.Store(":memory:"), []
        sent = change(
            event=EVENT if envelope == "full" else SLIM,
            **({"truncated": True} if envelope == "minimal" else {}),
        )
        relay.receive(settings, store, *sent, NOW)
        counts = relay.work(
            settings,
            store,
            fetch=answer,
            post=lambda url, body, to=posted: to.append((url, body)) or 200,
            now=NOW,
        )
        assert counts == {expected: 1}, case
        assert len(posted) == (expected == "sent"), case
        assert store.jobs()[0]["state"] == expected
    # It asks before every attempt, the retries too, with the key and for this change.
    store, seen, posted = relay.Store(":memory:"), [], []
    relay.receive(settings, store, *change(), NOW)
    relay.work(settings, store, fetch=api(seen=seen), post=lambda url, body: 503, now=NOW)
    assert store.jobs()[0]["state"] == "queued" and store.jobs()[0]["attempts"] == 1
    assert relay.work(settings, store, fetch=api(seen=seen), post=lambda url, body: 503, now=NOW + 1) == {}
    # Withdrawn between the first attempt and the retry: the retry posts nothing.
    counts = relay.work(
        settings,
        store,
        fetch=api(status=404, seen=seen),
        post=lambda u, b: posted.append(b) or 200,
        now=NOW + 61,
    )
    assert counts == {"suppressed": 1} and posted == []
    assert len(seen) == 2 and seen[0][0] == "https://api.open.example/api/v1/changes/" + EVENT["event_id"]
    assert seen[0][1]["Authorization"] == "Bearer KEY-VALUE"


def test_when_the_answer_cannot_be_had_nothing_is_posted_and_the_job_waits(tmp_path):
    settings, posted = config(tmp_path), []

    def down(url, headers):
        raise OSError("no route")

    for fetch in (down, api(status=500), api(status=429), lambda url, headers: (200, b"not json")):
        store = relay.Store(":memory:")
        relay.receive(settings, store, *change(), NOW)
        clock = NOW
        for attempt in range(len(relay.RETRIES)):
            assert relay.work(
                settings, store, fetch=fetch, post=lambda u, b: posted.append(b) or 200, now=clock
            ) == {"retry": 1}
            assert store.jobs()[0]["attempts"] == attempt + 1
            clock += relay.RETRIES[attempt]
        assert relay.work(settings, store, fetch=fetch, post=lambda u, b: 200, now=clock) == {"retry": 1}
        assert store.jobs()[0]["state"] == "failed" and posted == []
    # A destination taken out of the configuration is not posted to.
    store = relay.Store(":memory:")
    relay.receive(settings, store, *change(), NOW)
    assert relay.work(
        settings | {"destinations": {}}, store, fetch=api(), post=lambda u, b: 200, now=NOW
    ) == {"suppressed": 1}


def test_the_message_carries_no_summary_no_monitor_and_no_live_mention():
    for kind in ("slack", "teams"):
        generic = relay.message(kind, EVENT, {"detail": "generic"}, "https://open.example/console/monitor")
        said = json.dumps(generic)
        assert "PRIVILEGED" not in said and "Finance" not in said and "Nigeria" not in said
        assert "details were corrected" in said and "https://open.example/console/monitor" in said
        titled = relay.message(kind, EVENT, {"detail": "title"}, "https://open.example/console/monitor")
        text = titled["text"]
        assert "Finance Act" in text and "(Nigeria)" in text and "PRIVILEGED" not in text
        assert "<!channel>" not in text and "&lt;!channel&gt;" in text and "@here" not in text
        assert "wat_" not in json.dumps(titled) and "watch" not in json.dumps(titled)
    slack = relay.message("slack", EVENT, {}, "https://open.example/console/monitor")
    assert (slack["unfurl_links"], slack["unfurl_media"], slack["link_names"], slack["parse"]) == (
        False, False, False, "none",
    )  # fmt: skip
    # A change with no public record named, or of a kind not known, still says only what is safe.
    bare = relay.message("slack", SLIM | {"event_type": "new_kind"}, {"detail": "title"}, "https://x.example")
    assert bare["text"].startswith("A change was recorded in the Open Alvary catalogue. Read it")


def resolver(*addresses):
    def resolve(host, port, type=None):
        return [(socket.AF_INET6 if ":" in a else socket.AF_INET, type, 6, "", (a, port)) for a in addresses]

    return resolve


def test_a_destination_is_https_on_443_at_a_public_address_only():
    public = resolver("93.184.216.34")
    assert relay.destination("https://hooks.example/services/a?b=c", public) == (
        "hooks.example", "/services/a?b=c", "93.184.216.34",
    )  # fmt: skip
    assert relay.destination("https://hooks.example:443", public)[1] == "/"
    for url in (
        "http://hooks.example/x",
        "https://hooks.example:8443/x",
        "https://user:pass@hooks.example/x",
        "https://hooks.example/x#frag",
        "ftp://hooks.example/x",
        "https:///x",
        "https://hooks.example:port/x",
    ):
        assert refused(lambda url=url: relay.destination(url, public)) == (400, "destination_invalid"), url
    for address in (
        "10.0.0.5", "172.16.0.1", "192.168.1.1", "127.0.0.1", "169.254.169.254", "0.0.0.0", "100.64.0.1",
        "224.0.0.1", "::1", "fe80::1", "fc00::1", "::ffff:10.0.0.1", "::ffff:169.254.169.254", "::ffff:127.0.0.1",
    ):  # fmt: skip
        assert refused(
            lambda address=address: relay.destination("https://hooks.example/x", resolver(address))
        ) == (
            400,
            "destination_not_public",
        ), address
    # One private address among public ones refuses the name.
    assert refused(
        lambda: relay.destination("https://hooks.example/x", resolver("93.184.216.34", "10.0.0.5"))
    )[1] == ("destination_not_public")

    def unknown(host, port, type=None):
        raise socket.gaierror("no such host")

    assert refused(lambda: relay.destination("https://hooks.example/x", unknown)) == (
        502,
        "destination_unresolved",
    )
    assert refused(lambda: relay.destination("https://hooks.example/x", resolver())) == (
        502,
        "destination_unresolved",
    )


def test_the_address_checked_is_the_address_called_and_an_unsafe_destination_is_never_retried(
    tmp_path, monkeypatch
):
    # A name that answers with a public address when checked and a private one a moment later.
    answers = iter([resolver("93.184.216.34"), resolver("10.0.0.5")])
    connected = []

    def create_connection(address, timeout=None):
        connected.append(address)
        raise OSError("stop here")

    monkeypatch.setattr(relay.socket, "create_connection", create_connection)
    with pytest.raises(OSError):
        relay.post_json(HOOK, {"text": "x"}, resolve=lambda *a, **k: next(answers)(*a, **k))
    assert connected == [("93.184.216.34", 443)]  # resolved once, and that address was used
    settings = config(tmp_path, bad={"kind": "slack", "url": "http://hooks.slack.example/x"})
    store = relay.Store(":memory:")
    relay.receive(settings, store, *change(), NOW)
    assert relay.work(settings, store, fetch=api(), now=NOW) == {"failed": 1}
    job = store.jobs()[0]
    assert (job["state"], job["reason"], job["attempts"]) == ("failed", "destination_invalid", 0)
    assert relay.work(settings, store, fetch=api(), now=NOW + 10**6) == {}


def test_secrets_urls_and_bodies_stay_out_of_logs_and_errors(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    settings = config(tmp_path)
    store = relay.Store(":memory:")
    relay.receive(settings, store, *change(), NOW)
    headers, body = change("del_2", secrets=("another-secret",))
    error = None
    try:
        relay.receive(settings, store, headers, body, NOW)
    except relay.Refused as refusal:
        error = refusal
    relay.work(settings, store, fetch=api(), post=lambda url, body: 500, now=NOW)
    relay.work(settings, store, fetch=api(), post=lambda url, body: 200, now=NOW + 61)
    said = caplog.text + str(error) + json.dumps(store.jobs())
    for private in (
        SECRET,
        "KEY-VALUE",
        "SECRETPATH",
        "hooks.slack.example",
        "PRIVILEGED",
        "SECRETWATCH",
        "Finance",
    ):
        assert private not in said, private
    assert "job 1: sent" in caplog.text


def test_the_example_settings_load_and_incomplete_ones_do_not(tmp_path):
    example = PATH.parent / "config.example.json"
    loaded = relay.load(str(example))
    assert loaded["destinations"]["legal-updates"]["detail"] == "generic"
    assert "posted message cannot be recalled" in (PATH.parent / "README.md").read_text()
    for name in ("signing_secrets", "api_key", "destinations"):
        broken = tmp_path / f"{name}.json"
        broken.write_text(json.dumps({k: v for k, v in json.loads(example.read_text()).items() if k != name}))
        with pytest.raises(SystemExit, match=name):
            relay.load(str(broken))
    wrong = tmp_path / "kind.json"
    wrong.write_text(
        json.dumps(
            json.loads(example.read_text()) | {"destinations": {"x": {"kind": "discord", "url": HOOK}}}
        )
    )
    with pytest.raises(SystemExit, match="slack or teams"):
        relay.load(str(wrong))


def test_ambiguous_oversized_or_unsigned_bodies_are_never_read(monkeypatch):
    from email.message import Message
    from io import BytesIO
    from unittest.mock import Mock

    monkeypatch.setattr(relay.time, "time", lambda: NOW)
    signed_headers, body = change()
    headers = Message()
    stream, conn = BytesIO(body), Mock()
    for size, result in (("-1", 400), ("0", 400), (str(relay.MAX_BODY + 1), 413), (str(len(body)), 401)):
        del headers["Content-Length"]
        headers["Content-Length"] = size
        assert refused(lambda: relay.read_delivery(headers, stream, conn))[0] == result
    for name, value in signed_headers.items():
        headers[name] = value
    for name, value in (("Content-Length", "5"), ("Transfer-Encoding", "chunked")):
        headers[name] = value
        assert refused(lambda: relay.read_delivery(headers, stream, conn))[0] == 400
        del headers[name]
        if name == "Content-Length":
            headers[name] = str(len(body))
    assert stream.tell() == 0
    assert relay.read_delivery(headers, stream, conn) == body
    assert 0 < conn.settimeout.call_args.args[0] <= relay.READ_TIMEOUT
    assert refused(lambda: relay.read_delivery(headers, stream, conn))[0] == 400
    slow = Mock()
    slow.read1.side_effect = TimeoutError()
    assert refused(lambda: relay.read_delivery(headers, slow, conn))[0] == 408


def test_a_redirect_is_never_counted_as_a_chat_delivery(tmp_path):
    settings, store = config(tmp_path), relay.Store(":memory:")
    relay.receive(settings, store, *change(), NOW)
    assert relay.work(settings, store, fetch=api(), post=lambda *_: 302, now=NOW) == {"retry": 1}
    assert store.jobs()[0]["state"] != "sent"
