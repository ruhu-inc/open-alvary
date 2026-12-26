"""A reference relay from Open Alvary webhooks to Slack or Microsoft Teams. You run it; Open Alvary does not.

Open Alvary sends signed webhooks and never formats messages for a chat vendor. This program is a
template for doing that yourself. It uses only Python's standard library and imports nothing from Open
Alvary, so it can be copied out of this repository and kept on your own server.

What it does, in order:

1. Receives a webhook, checks its signature (`Open-Alvary-Signature`, within 300 seconds, any of the
   signing secrets you hold during a rotation) and its shape.
2. Answers the verification challenge Open Alvary sends when the endpoint is added.
3. For a change: writes one job per destination to its own database, together with the record that this
   delivery and this revision of the change were taken, and only then answers 2xx. A crash after the
   answer loses nothing, and a retry of the same delivery adds nothing.
4. A worker sends each job. Before every attempt it asks Open Alvary for the change again
   (`GET /api/v1/changes/{event_id}`): a change that is no longer served, that has a newer revision, or
   that belongs to another feed epoch is not posted. This holds for the full and the minimal webhook.
5. Posts a short message with no summary, no monitor names or IDs and no filters, with mentions and
   link previews switched off.

A message posted to a chat channel cannot be recalled by this program or by Open Alvary: a change
withdrawn after it was posted stays in the channel until a person removes it. Keep the default,
`detail: "generic"`, for any channel whose membership you are not sure of.

Run it:  python relay.py serve CONFIG.json    (the receiver, behind your own HTTPS)
         python relay.py work CONFIG.json     (the worker, once; run it every minute)
"""

import hashlib
import hmac
import http.client
import ipaddress
import json
import logging
import socket
import sqlite3
import ssl
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, urlsplit

log = logging.getLogger("chat_relay")
TOLERANCE = 300  # seconds either side of now
MAX_BODY = 512_000
READ_TIMEOUT = 10
RETRIES = (60, 300, 1800, 7200)  # seconds before each further attempt; then the job is given up
LABELS = {
    "catalogue_added": "A record was added",
    "metadata_corrected": "A record's details were corrected",
    "text_version_published": "A text was published",
    "legal_effect_recorded": "A legal effect was recorded",
    "withdrawal": "A record was withdrawn",
    "coverage_changed": "Coverage changed",
    "membership_recorded": "A membership was recorded",
    "suspension_recorded": "A suspension was recorded",
    "treatment_recorded": "A treatment was recorded",
    "rights_changed": "A record's rights changed",
}


class Refused(Exception):
    """A request or a destination this relay will not act on. The message never holds a secret or a URL."""

    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status, self.code = status, code


# ---------- the signature ----------
def signed_by(
    secrets: list[str], body: bytes, timestamp: str, signature: str, now: float | None = None
) -> bool:
    """Whether one of ``secrets`` signed ``timestamp.body``, and recently. Constant-time. During a
    rotation Open Alvary signs with every current key, and you may hold the old and the new secret."""
    try:
        stamp = int(timestamp)
    except (TypeError, ValueError):
        return False
    if abs((time.time() if now is None else now) - stamp) > TOLERANCE:
        return False
    sent = [part.strip().removeprefix("v1=") for part in (signature or "").split(",") if part.strip()]
    found = False
    for secret in secrets:
        expected = hmac.new(secret.encode(), f"{stamp}.".encode() + body, hashlib.sha256).hexdigest()
        for part in sent:
            found |= hmac.compare_digest(expected, part)
    return found


# ---------- what was taken, and what is still to send ----------
class Store:
    """The relay's own record: jobs to send, and what was already taken. One SQLite file."""

    def __init__(self, path: str):
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")  # an answer of 2xx means it is on disk
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS job (
                id INTEGER PRIMARY KEY,
                tenant TEXT NOT NULL, destination TEXT NOT NULL, delivery_id TEXT NOT NULL,
                feed_epoch TEXT NOT NULL, event_id TEXT NOT NULL, event_revision INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                state TEXT NOT NULL DEFAULT 'queued'
                    CHECK (state IN ('queued', 'sent', 'suppressed', 'failed')),
                reason TEXT, attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt_at REAL NOT NULL, created_at REAL NOT NULL,
                UNIQUE (tenant, destination, feed_epoch, event_id, event_revision)
            );
            CREATE TABLE IF NOT EXISTS taken (
                tenant TEXT NOT NULL, destination TEXT NOT NULL, delivery_id TEXT NOT NULL,
                PRIMARY KEY (tenant, destination, delivery_id)
            );
            """
        )

    def accept(self, tenant: str, destinations: list[str], delivery_id: str, event: dict, now: float) -> int:
        """Record the delivery and queue its jobs in one transaction. Returns how many jobs were new: a
        delivery sent again, or the same revision of a change under another delivery, queues none."""
        queued = 0
        self.db.execute("BEGIN IMMEDIATE")
        try:
            for destination in destinations:
                first = self.db.execute(
                    "INSERT OR IGNORE INTO taken VALUES (?, ?, ?)", (tenant, destination, delivery_id)
                ).rowcount
                if not first:
                    continue
                queued += self.db.execute(
                    "INSERT OR IGNORE INTO job (tenant, destination, delivery_id, feed_epoch, event_id,"
                    " event_revision, event_type, next_attempt_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        tenant,
                        destination,
                        delivery_id,
                        event["feed_epoch"],
                        event["event_id"],
                        event["event_revision"],
                        event["event_type"],
                        now,
                        now,
                    ),
                ).rowcount
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        return queued

    def due(self, now: float) -> list[dict]:
        rows = self.db.execute(
            "SELECT id, tenant, destination, feed_epoch, event_id, event_revision, event_type, attempts"
            " FROM job WHERE state = 'queued' AND next_attempt_at <= ? ORDER BY id",
            (now,),
        )
        names = [c[0] for c in rows.description]
        return [dict(zip(names, row, strict=True)) for row in rows]

    def finish(self, job_id: int, state: str, reason: str | None = None) -> None:
        self.db.execute("UPDATE job SET state = ?, reason = ? WHERE id = ?", (state, reason, job_id))

    def retry(self, job: dict, now: float, reason: str) -> None:
        if job["attempts"] >= len(RETRIES):
            self.finish(job["id"], "failed", reason)
            return
        self.db.execute(
            "UPDATE job SET attempts = attempts + 1, next_attempt_at = ?, reason = ? WHERE id = ?",
            (now + RETRIES[job["attempts"]], reason, job["id"]),
        )

    def jobs(self) -> list[dict]:
        rows = self.db.execute("SELECT * FROM job ORDER BY id")
        names = [c[0] for c in rows.description]
        return [dict(zip(names, row, strict=True)) for row in rows]


# ---------- the receiver ----------
def _event(sent) -> dict:
    """The identity of the change a webhook carries, full or minimal: nothing else is kept."""
    event = sent.get("event") if isinstance(sent, dict) else None
    if not isinstance(event, dict):
        raise Refused(400, "invalid_body")
    kept = {k: event.get(k) for k in ("feed_epoch", "event_id", "event_revision", "event_type")}
    if (
        not all(
            isinstance(kept[k], str) and 0 < len(kept[k]) <= 100
            for k in ("feed_epoch", "event_id", "event_type")
        )
        or not isinstance(kept["event_revision"], int)
        or isinstance(kept["event_revision"], bool)
        or kept["event_revision"] < 1
    ):
        raise Refused(400, "invalid_body")
    return kept


def receive(
    config: dict, store: Store, headers: dict, body: bytes, now: float | None = None
) -> tuple[int, dict]:
    """Answer one webhook. A change is on disk, with its deduplication record, before this returns 2xx;
    nothing downstream is contacted here, so a slow chat service never delays the answer."""
    now = time.time() if now is None else now
    headers = {k.lower(): v for k, v in headers.items()}
    if len(body) > MAX_BODY:
        raise Refused(413, "too_large")
    if not signed_by(
        config["signing_secrets"],
        body,
        headers.get("open-alvary-timestamp", ""),
        headers.get("open-alvary-signature", ""),
        now,
    ):
        raise Refused(401, "invalid_signature")
    try:
        sent = json.loads(body)
    except ValueError:
        raise Refused(400, "invalid_body") from None
    kind = sent.get("type") if isinstance(sent, dict) else None
    delivery = headers.get("open-alvary-delivery", "")
    if not isinstance(sent.get("delivery_id") if isinstance(sent, dict) else None, str) or (
        sent["delivery_id"] != delivery or not 0 < len(delivery) <= 100
    ):
        raise Refused(400, "invalid_body")
    if kind == "endpoint.verification":
        if not isinstance(sent.get("challenge"), str):
            raise Refused(400, "invalid_body")
        return 200, {"challenge": sent["challenge"]}
    if kind == "endpoint.test":
        return 200, {"received": True}
    if kind != "change":
        raise Refused(400, "invalid_body")
    queued = store.accept(config["tenant"], sorted(config["destinations"]), delivery, _event(sent), now)
    log.info("delivery taken: %s new job(s)", queued)  # never the body, a secret or a URL
    return 202, {"queued": queued}


# ---------- a destination that is safe to call ----------
def public_addresses(host: str, resolve=socket.getaddrinfo) -> list[str]:
    """The addresses of ``host``, refused unless every one of them is a public address: not private,
    loopback, link-local (which holds the cloud metadata address), multicast, reserved or unspecified,
    as written or mapped into IPv6."""
    try:
        found = {info[4][0] for info in resolve(host, 443, type=socket.SOCK_STREAM)}
    except OSError:
        raise Refused(502, "destination_unresolved") from None
    if not found:
        raise Refused(502, "destination_unresolved")
    for text in found:
        address = ipaddress.ip_address(text.split("%")[0])
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        if not address.is_global or address.is_multicast:
            raise Refused(400, "destination_not_public")
    return sorted(found)


def destination(url: str, resolve=socket.getaddrinfo) -> tuple[str, str, str]:
    """(host, path, the one address to connect to) for a destination URL: HTTPS on port 443 only, with
    no user, password or fragment. The address is chosen here and connected to as chosen, so a name
    that resolves differently a moment later cannot move the request elsewhere."""
    parts = urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        raise Refused(400, "destination_invalid") from None
    if parts.scheme != "https" or not parts.hostname or port not in (None, 443):
        raise Refused(400, "destination_invalid")
    if parts.username or parts.password or parts.fragment:
        raise Refused(400, "destination_invalid")
    path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
    return parts.hostname, path, public_addresses(parts.hostname, resolve)[0]


class _Pinned(http.client.HTTPSConnection):
    """HTTPS to one vetted address, with the certificate checked against the destination's name."""

    def __init__(self, host: str, address: str, timeout: float):
        super().__init__(host, 443, timeout=timeout, context=ssl.create_default_context())
        self._address = address

    def connect(self):
        raw = socket.create_connection((self._address, 443), self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


def post_json(url: str, payload: dict, resolve=socket.getaddrinfo, timeout: float = 10) -> int:
    """POST to a destination. Redirects are not followed: a redirect is a failure."""
    host, path, address = destination(url, resolve)
    connection = _Pinned(host, address, timeout)
    try:
        body = json.dumps(payload).encode()
        connection.request("POST", path, body, {"Content-Type": "application/json", "Host": host})
        return connection.getresponse().status
    finally:
        connection.close()


# ---------- asking Open Alvary again ----------
def current(config: dict, job: dict, fetch=None) -> tuple[str, dict | None]:
    """What Open Alvary serves for the job's change now: ("ok", the change) when it is still served at
    the same revision in the same feed epoch; ("suppress", None) when it is not; ("later", None) when
    the answer could not be had. ``fetch(url, headers) -> (status, body)``."""
    fetch = fetch or _get
    url = config["api_base"].rstrip("/") + "/api/v1/changes/" + quote(job["event_id"], safe="")
    try:
        status, body = fetch(
            url, {"Authorization": "Bearer " + config["api_key"], "Accept": "application/json"}
        )
    except OSError:
        return "later", None
    if status in (404, 410):
        return "suppress", None
    if status != 200:
        return "later", None
    try:
        event = json.loads(body)
    except ValueError:
        return "later", None
    same = (
        isinstance(event, dict)
        and event.get("event_id") == job["event_id"]
        and event.get("event_revision") == job["event_revision"]
        and event.get("feed_epoch") == job["feed_epoch"]
    )
    return ("ok", event) if same else ("suppress", None)


def _get(url: str, headers: dict) -> tuple[int, bytes]:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise OSError("The API base must be HTTPS")
    connection = http.client.HTTPSConnection(parts.hostname, parts.port or 443, timeout=10)
    try:
        connection.request("GET", parts.path + ("?" + parts.query if parts.query else ""), headers=headers)
        answer = connection.getresponse()
        return answer.status, answer.read(MAX_BODY)
    finally:
        connection.close()


# ---------- the message ----------
def _plain(text: str) -> str:
    """Text that a chat service shows as written: no markup, no mention, no link it did not get."""
    for mark, safe in (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;")):
        text = text.replace(mark, safe)
    # A zero-width space after "@" stops @channel, @here, @everyone and @name from notifying anyone.
    return " ".join(text.replace("@", "@\u200b").split())[:300]


def message(kind: str, event: dict, settings: dict, console_url: str) -> dict:
    """The post for one change. Never the change's summary, the monitors it matched or their filters.
    ``detail: "title"`` adds the record's title and country, as Open Alvary serves them now; the default,
    ``"generic"``, says only that a change of this kind was recorded and where to read it."""
    line = LABELS.get(event.get("event_type"), "A change was recorded") + " in the Open Alvary catalogue."
    work, place = event.get("work") or {}, event.get("jurisdiction") or {}
    if settings.get("detail") == "title" and isinstance(work.get("title"), str) and work["title"].strip():
        line += " " + _plain(work["title"])
        if isinstance(place.get("name"), str):
            line += " (" + _plain(place["name"]) + ")"
        line += "."
    link = _plain(console_url)
    if kind == "teams":
        return {"text": f"{line} Read it in your monitor inbox: {link}"}
    return {
        "text": f"{line} Read it in your monitor inbox: {link}",
        "unfurl_links": False,
        "unfurl_media": False,
        "link_names": False,
        "parse": "none",
    }


# ---------- the worker ----------
def work(config: dict, store: Store, *, fetch=None, post=post_json, now: float | None = None) -> dict:
    """Send what is due, once. Before each attempt the change is asked for again; a change no longer
    served as it was is not posted. Returns how many jobs ended in each state this run."""
    now = time.time() if now is None else now
    counts: dict[str, int] = {}

    def count(state: str) -> None:
        counts[state] = counts.get(state, 0) + 1

    for job in store.due(now):
        settings = config["destinations"].get(job["destination"])
        if job["tenant"] != config["tenant"] or settings is None:
            store.finish(job["id"], "suppressed", "destination_removed")
            count("suppressed")
            continue
        state, event = current(config, job, fetch)
        if state == "suppress":
            store.finish(job["id"], "suppressed", "not_current")
            count("suppressed")
            continue
        if state == "later":
            store.retry(job, now, "recheck_unavailable")
            count("retry")
            continue
        try:
            status = post(settings["url"], message(settings["kind"], event, settings, config["console_url"]))
        except Refused as refused:
            store.finish(job["id"], "failed", refused.code)  # an unsafe destination is never retried
            count("failed")
            continue
        except OSError:
            status = 0
        if 200 <= status < 300:
            store.finish(job["id"], "sent")
            count("sent")
        else:
            store.retry(job, now, f"destination_{status or 'unreachable'}")
            count("retry")
        log.info("job %s: %s", job["id"], "sent" if 200 <= status < 300 else "not sent")
    return counts


def load(path: str) -> dict:
    with open(path) as file:
        config = json.load(file)
    for name in (
        "tenant",
        "signing_secrets",
        "api_base",
        "api_key",
        "console_url",
        "database",
        "destinations",
    ):
        if not config.get(name):
            raise SystemExit(f"{name} is missing from the configuration")
    for name, settings in config["destinations"].items():
        if settings.get("kind") not in ("slack", "teams"):
            raise SystemExit(f"Destination {name}: kind must be slack or teams")
        settings.setdefault("detail", "generic")
    return config


def read_delivery(headers, stream, connection) -> bytes:
    """Reject ambiguous framing and unsigned requests before consuming a body."""
    lengths = headers.get_all("Content-Length", [])
    if headers.get_all("Transfer-Encoding") or len(lengths) != 1:
        raise Refused(400, "invalid_length")
    raw = lengths[0].strip()
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 10 or int(raw) == 0:
        raise Refused(400, "invalid_length")
    length = int(raw)
    if length > MAX_BODY:
        raise Refused(413, "too_large")
    for name in ("Open-Alvary-Timestamp", "Open-Alvary-Signature"):
        values = headers.get_all(name, [])
        if len(values) != 1 or not values[0].strip() or not values[0].isascii():
            raise Refused(401, "invalid_signature")
    stamp = headers["Open-Alvary-Timestamp"]
    if not stamp.isdecimal() or len(stamp) > 12 or abs(time.time() - int(stamp)) > TOLERANCE:
        raise Refused(401, "invalid_signature")
    deadline = time.monotonic() + READ_TIMEOUT
    body = bytearray()
    while len(body) < length:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise Refused(408, "read_timeout")
        connection.settimeout(remaining)
        try:
            part = stream.read1(length - len(body))
        except TimeoutError:
            raise Refused(408, "read_timeout") from None
        if not part:
            raise Refused(400, "short_body")
        body.extend(part)
    return bytes(body)


def serve(config: dict) -> None:
    store = Store(config["database"])

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(READ_TIMEOUT)
            super().setup()

        def do_POST(self):
            try:
                data = read_delivery(self.headers, self.rfile, self.connection)
                status, answer = receive(config, store, dict(self.headers), data)
            except Refused as refused:
                status, answer = refused.status, {"error": refused.code}
            except Exception:
                log.error("a delivery could not be taken")  # no detail: it may hold the body
                status, answer = 500, {"error": "unavailable"}
            body = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # the default line would log every request path
            pass

    ThreadingHTTPServer(
        (config.get("listen", "127.0.0.1"), int(config.get("port", 8787))), Handler
    ).serve_forever()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if len(sys.argv) != 3 or sys.argv[1] not in ("serve", "work"):
        raise SystemExit(__doc__)
    settings = load(sys.argv[2])
    if sys.argv[1] == "serve":
        serve(settings)
    else:
        print(json.dumps(work(settings, Store(settings["database"]))))
