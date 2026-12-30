"""Watches, their inbox and email preferences (SUB C2, changes-contracts.md).

A watch belongs to an organisation and the person who made it. Shared watches (plans that allow
them) are visible to every member; only the owner edits one, and each member chooses their own
email. Filters are the change feed's own; a watch matches only changes committed after it starts.
Plan limits come from the organisation's tier allowance. Filters never enter logs or the audit
trail: they can reveal what a client is working on.
"""

import dataclasses
import hashlib
import json
import re
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import text

from accounts.ids import new_id, valid
from accounts.store import AccountError, Accounts
from changes import cards, series
from changes.cards import with_card
from changes.feed import OPT_IN, TYPES, Feed, FeedError, Filters, _Visibility, keyword_stands
from changes.limits import (
    CATCH_UP,
    INBOX_BATCH,
    INBOX_SCAN,
    KEYWORD_LIMIT,
    MATCHING_LATE,
    PACK_MEMBERS,
    SERIES_OFF_SHOWN_DAYS,
)
from changes.record import issuer_recorded

# Pinned matching rules; a change needs a visible new revision (SUB-03). A monitor saved under
# "lexical-1" may list no kinds of change, which means every kind but those told only on request. One
# saved or given new filters since is "lexical-2": it lists its kinds, so it says exactly what it tells
# of, and a kind added to Open Alvary later is not added to it unasked (M11b-04).
MATCHER = "lexical-2"
# Retain retired types in the feed and stored filters for corrections to historical events.
RETIRED = ("treatment_recorded",)
KINDS = tuple(sorted(t for t in TYPES if t not in OPT_IN and t not in RETIRED))
FIXED_KINDS = (
    "This monitor tells you of the kinds of change listed here. A kind that Open Alvary adds later is"
    " not added to it: edit the monitor to add one."
)
REFERENCES_NOTICE = (
    "Reviewed references tell you that another record cites a record this monitor matches. They are"
    " never a reading of how a court treated it. They reach your inbox and your email digest. A webhook"
    " receives them only if you allow it for this monitor, on the webhook itself."
)
# A pack (M11b-03) is several ordinary monitors made together: "this country, or that authority" is
# two monitors, since one monitor's filters all have to hold at once. Nothing joins them afterwards.
PACK_NOTICE = (
    "Each line becomes a monitor of its own. You can rename, edit, pause or delete each one afterwards."
    " Nothing changes them later: an authority that appears in a pack after you create it is not added"
    " for you. A change that several of them match is shown once."
)
PACK_CHANGED = (
    "What this would create has changed since you looked at it. Look at the list again, then create it."
)
PACK_HELD = "You already have every one of those monitors."
EMAIL = ("off", "daily", "weekly")
DIMENSIONS = ("jurisdiction", "work", "type", "class", "language", "issuer", "collection")
# Said of a saved monitor that follows a series which is not public now, whatever the reason: one never
# checked, one recorded twice and one whose last public record was withdrawn read the same (M11b-02).
SERIES_GONE = (
    "A series this monitor follows is no longer available. New changes cannot match it now. You can"
    " pause or remove the monitor."
)
SERIES_OFF = "Following by series is switched off for now. This monitor has been paused since {since}."
SERIES_WAS_OFF = (
    "This monitor was paused from {since} to {until}, while following by series was switched off."
    " Only withdrawal notices for everyone were sent during the pause."
)
# For how long after the filter comes back a monitor says it was paused.
# Said of a saved monitor that follows an authority with no public record now, whatever the reason: a
# record moved to another authority and one withheld read the same (M11a-01).
NO_PUBLIC_WORKS = (
    "An authority this monitor follows has no public records that new changes can match now. You can"
    " pause or remove the monitor."
)
TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


NO_WITHDRAWALS = (
    "This monitor will not tell you when a record or a text is withdrawn, because its kinds of change"
    " leave out “Withdrawn”. It cannot send to a webhook."
)
KEEPS_WITHDRAWALS = (
    "This monitor sends to a webhook, so it must keep “Withdrawn” among its kinds of change. Detach"
    " the webhook first if you want to leave withdrawals out."
)
WEBHOOK_PAUSED = (
    "This monitor's changes are not sent to its webhook, because its kinds of change leave out"
    " “Withdrawn”. Add it here, or choose another monitor for the webhook."
)
ISSUER_NOTICE = (
    "Matches the one catalogue authority recorded for each record: a record issued by several bodies is"
    " found under one of them only. {since} Changes about a country's coverage, memberships or suspensions are"
    " not matched."
)


def issuer_notice(since) -> str:
    """The fixed words on following an authority, with the day changes began to be recorded by authority."""
    since = since and since.astimezone(UTC)
    day = f"{since.day} {series.MONTHS[since.month - 1]} {since.year}" if since else None
    return ISSUER_NOTICE.format(
        since=f"Changes recorded before {day} are not matched."
        if day
        else "No change has been recorded by authority yet, so nothing earlier is matched."
    )


def hears_withdrawals(filters: dict) -> bool:
    """Whether a monitor's filters let a withdrawal through: no kinds listed, or withdrawals among them."""
    kinds = (filters or {}).get("type") or []
    return not kinds or "withdrawal" in kinds


def plan_limits(access: dict) -> dict:
    """What the organisation's plan allows (D19 proposals in accounts/tiers.json)."""
    if access.get("state") != "active":
        return {"watches": 0, "digest": "off", "shared": False}
    allowance = (access.get("tier") or {}).get("allowance") or {}
    return {
        "watches": int(allowance.get("watches", 3)),
        "digest": allowance.get("digest", "weekly"),
        "shared": bool(allowance.get("shared_watches", False)),
    }


def parse_filters(raw) -> Filters:
    """A watch's filters: the feed's filter object, with at least one dimension."""
    if not isinstance(raw, dict) or not set(raw) <= {*DIMENSIONS, "q"}:
        raise AccountError("invalid_input", 400, "Choose what to monitor.")
    values = {}
    for name in DIMENSIONS:
        given = raw.get(name) or []
        if not isinstance(given, list) or not all(isinstance(v, str) for v in given):
            raise AccountError("invalid_input", 400, "Choose what to monitor.")
        values[name] = given
    if raw.get("q"):
        if not isinstance(raw["q"], str):
            raise AccountError("invalid_input", 400, "The keyword must be text.")
        values["q"] = [raw["q"]]
    try:
        filters = Filters.parse(values)
    except FeedError as error:
        raise AccountError(error.code, 400, error.detail) from None
    if not any(
        (
            filters.jurisdiction,
            filters.work,
            filters.type,
            filters.cls,
            filters.language,
            filters.issuer,
            filters.collection,
            filters.q,
        )
    ):
        raise AccountError(
            "invalid_input", 400, "Choose at least one country, record, authority, series, type or keyword."
        )
    return filters


# A catalogue search made into a monitor (M11a). A monitor keeps the search's words, countries, document
# types and languages. The other things a search can narrow by are no part of a change, so a monitor
# cannot keep them: they are named to the person and stored nowhere.
SEARCH_KEPT = {"jurisdiction": "jurisdiction", "type": "class", "language": "language"}
SEARCH_DROPPED = {"year": "Year", "status": "Status", "access": "Text"}
SEARCH_MATCHING = (
    "A monitor matches whole words in a record's title and citation and in the summary of each change. It"
    " does not read the full text, so it can match fewer records than this search found."
)
SEARCH_STARTS = "A monitor tells you of changes recorded after you save it, not of what is already there."


def from_search(search) -> tuple[dict, list[dict]]:
    """A monitor's filters for a search as the catalogue's search page sent it, and what was left out.
    Nothing is shortened to fit: words past the limit are refused, and so is a search of which nothing
    a monitor can keep is left."""
    if not isinstance(search, dict) or not set(search) <= {"q", *SEARCH_KEPT, *SEARCH_DROPPED}:
        raise AccountError("invalid_input", 400, "This search can't be made into a monitor.")
    if not all(isinstance(v, str) for v in search.values()):
        raise AccountError("invalid_input", 400, "This search can't be made into a monitor.")
    words = search.get("q", "").strip()
    if len(words) > KEYWORD_LIMIT:
        raise AccountError(
            "keyword_too_long",
            400,
            f"A monitor's keywords are limited to {KEYWORD_LIMIT} characters. Shorten the search first:"
            " nothing is cut off for you.",
        )
    raw = {kept: [search[name]] for name, kept in SEARCH_KEPT.items() if search.get(name, "").strip()}
    if words:
        raw["q"] = words
    dropped = [
        {"filter": name, "label": label, "value": search[name]}
        for name, label in SEARCH_DROPPED.items()
        if search.get(name, "").strip()
    ]
    if not raw:
        raise AccountError(
            "nothing_to_monitor",
            400,
            "A monitor can't keep any of this search's filters. Add words, a country, a document type or a"
            " language.",
        )
    return raw, dropped


def listed(filters: Filters) -> Filters:
    """The filters as a monitor keeps them from now on: with its kinds of change written out."""
    if any(kind in RETIRED for kind in filters.type):
        raise AccountError("invalid_filter", 400, "This change type is retired. Choose another type.")
    return filters if filters.type else dataclasses.replace(filters, type=KINDS)


def current_match(event, start_revision: int) -> bool:
    """Use the matcher's boundary again at dispatch, without rewriting inbox history.

    Each filter edit or resume moves the start to the committed high-water mark.
    Even restoring the old filters cannot revive a queued match from before that
    boundary. A withdrawal addressed to everyone remains a safety notice.
    """
    return event["publication_revision"] > start_revision or series.notice(event)


def stored_filters(canonical: dict) -> Filters:
    values = {k: v for k, v in canonical.items() if k != "q" and v}
    if canonical.get("q"):
        values["q"] = [canonical["q"]]
    return Filters.parse(values, stored=True)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Watches:
    def __init__(self, accounts: Accounts):
        self.accounts, self.engine = accounts, accounts.engine

    def _t(self, conn, name):
        return self.accounts._t(conn, name)

    # ---------- reading ----------
    def listing(self, person_id: str, organisation_id: str) -> dict:
        with self.engine.connect() as conn:
            self.accounts._membership(conn, person_id, organisation_id)
            rows = conn.execute(
                text(
                    f"SELECT w.*, m.email AS my_email, (w.owner_person_id = :p) AS mine,"
                    f" 0 AS unread FROM {self._t(conn, 'watch')} w LEFT JOIN {self._t(conn, 'watch_member')} m"
                    " ON m.watch_id = w.id AND m.person_id = :p WHERE w.organisation_id = :o"
                    " AND (w.owner_person_id = :p OR w.visibility = 'organisation') ORDER BY w.created_at"
                ),
                {"p": person_id, "o": organisation_id},
            ).mappings()
            rows = list(rows)
            starts = {r["id"]: r["start_revision"] for r in rows}
            watches = [self._view(dict(r)) for r in rows]
            unread, unread_changes = self._unread(conn, person_id, organisation_id)
            for watch in watches:
                watch["unread"] = unread.get(watch["id"], 0)
            followed = {a for w in watches for a in w["filters"].get("issuer") or ()}
            public = self._feed(conn).issuers(followed) if followed else {}
            held = set(
                conn.scalars(
                    text(
                        f"SELECT DISTINCT watch_id FROM {self._t(conn, 'webhook_endpoint_watch')}"
                        " WHERE watch_id = ANY(:ids) AND paused_at IS NOT NULL"
                    ),
                    {"ids": [w["id"] for w in watches]},
                )
            )
            followed_series = {s for w in watches for s in w["filters"].get("collection") or ()}
            real = {s: found[0] for s, found in series.families(conn, followed_series).items()}
            named = series.public(conn, set(real.values())) if real else {}
            off = series.windows(conn)["filter_off"] if followed_series else []
            for watch in watches:
                gone = any(a not in public for a in watch["filters"].get("issuer") or ())
                mine = [real[s] for s in watch["filters"].get("collection") or ()]
                # A series recorded twice is shown as the series it is, under that series' name.
                watch["collections"] = [named[s] for s in dict.fromkeys(mine) if s in named]
                pauses = self._series_paused(off, watch) if mine else []
                if pauses and series.serving() and all(s in named for s in mine):
                    from changes.routes import tokens

                    last = off[-1]
                    if last["to_revision"] is not None:
                        values = {"collection": list(dict.fromkeys(mine))}
                        cursor = Feed(conn, tokens(), "").period_cursor(
                            Filters.parse(values),
                            max(last["from_revision"], starts[watch["id"]]),
                            last["to_revision"],
                        )
                        if cursor:
                            watch["missed_changes"] = "/changes?" + urlencode(
                                values | {"cursor": cursor}, doseq=True
                            )
                watch["notices"] = (
                    [NO_PUBLIC_WORKS] * gone
                    + [SERIES_GONE] * any(s not in named for s in mine)
                    + pauses
                    + [WEBHOOK_PAUSED] * (watch["id"] in held)
                )
            total = conn.scalar(
                text(f"SELECT count(*) FROM {self._t(conn, 'watch')} WHERE organisation_id = :o"),
                {"o": organisation_id},
            )
            limits = plan_limits(self.accounts.access(organisation_id, conn))
            # default_kinds: what a monitor saved with no kinds named is given, for a form to say "every kind".
            return {
                "watches": watches,
                "unread": unread_changes,
                "limits": limits | {"used": total},
                "default_kinds": list(KINDS),
            }

    @staticmethod
    def _series_paused(off: list[dict], watch: dict) -> list[str]:
        """What a monitor that follows a series says of the times the filter by series was switched
        off: that it is paused now, or, for a while afterwards, from when to when it was."""

        def day(at):
            return f"{at.day} {series.MONTHS[at.month - 1]} {at.year}"

        said = []
        for window in off:
            if window["to_at"] is None:
                said.append(SERIES_OFF.format(since=day(window["from_at"])))
            elif watch["created_at"] < window["to_at"] and datetime.now(UTC) - window["to_at"] < timedelta(
                days=SERIES_OFF_SHOWN_DAYS
            ):
                said.append(SERIES_WAS_OFF.format(since=day(window["from_at"]), until=day(window["to_at"])))
        return said[-1:]

    @staticmethod
    def _view(row: dict) -> dict:
        return {
            "id": row["id"],
            "revision": row["revision"],
            "name": row["name"],
            "filters": row["filters"],
            "state": row["state"],
            "visibility": row["visibility"],
            "mine": row["mine"],
            "email": row.get("my_email") or "off",
            "unread": row.get("unread", 0),
            "matcher_revision": row["matcher_revision"],
            # Whether its kinds of change are written out, and so fixed until it is edited.
            "kinds_notice": FIXED_KINDS if (row["filters"] or {}).get("type") else None,
            "created_at": row["created_at"],
            "activated_at": row["activated_at"],
            "paused_at": row["paused_at"],
            # Resumed and still being told of what its pause held back.
            "catching_up": row["replay_from"] is not None,
            # Set where the monitors are listed: what this one's owner should know about it.
            "notices": [],
            # The public series it follows, as they are named now (set where the monitors are listed).
            "collections": [],
        }

    def _watch(self, conn, person_id, organisation_id, watch_id, *, owner=False, lock=False):
        if not valid(watch_id, "wat"):
            raise AccountError("not_found", 404, "No such monitor.")
        row = (
            conn.execute(
                text(
                    f"SELECT w.*, (w.owner_person_id = :p) AS mine FROM {self._t(conn, 'watch')} w WHERE w.id = :w"
                    " AND w.organisation_id = :o AND (w.owner_person_id = :p OR w.visibility = 'organisation')"
                    + (" FOR UPDATE" if lock else "")
                ),
                {"w": watch_id, "o": organisation_id, "p": person_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise AccountError("not_found", 404, "No such monitor.")
        if owner and not row["mine"]:
            raise AccountError("role_forbidden", 403, "Only the person who made this monitor can change it.")
        return dict(row)

    # ---------- writing ----------
    def create(self, person_id: str, organisation_id: str, data: dict, context=None) -> dict:
        name = " ".join(str(data.get("name") or "").split())
        if not 1 <= len(name) <= 100:
            raise AccountError("invalid_input", 400, "Give the monitor a name of 1 to 100 characters.")
        filters = listed(parse_filters(data.get("filters")))
        email = data.get("email", "off")
        visibility = data.get("visibility", "private")
        with self.engine.begin() as conn:
            self.accounts._membership(conn, person_id, organisation_id, lock=True)
            limits = plan_limits(self.accounts.access(organisation_id, conn))
            self._check_channels(limits, email, visibility)
            used = conn.scalar(
                text(f"SELECT count(*) FROM {self._t(conn, 'watch')} WHERE organisation_id = :o"),
                {"o": organisation_id},
            )
            if used >= limits["watches"]:
                raise AccountError(
                    "limit_reached",
                    409,
                    f"Your plan includes {limits['watches']} monitors. See Plan and limits for more.",
                )
            feed = self._feed(conn)
            self._validate(feed, filters)
            return self._insert(
                conn, person_id, organisation_id, name, filters, email, visibility, feed, context
            )

    def _insert(self, conn, person_id, organisation_id, name, filters, email, visibility, feed, context):
        """One monitor, checked by its caller, starting at the log's end."""
        watch_id = new_id("wat")
        conn.execute(
            text(
                f"INSERT INTO {self._t(conn, 'watch')} (id, organisation_id, owner_person_id, name, filters,"
                " filter_hash, matcher_revision, visibility, start_epoch, start_revision) VALUES (:id, :o, :p,"
                " :name, CAST(:filters AS jsonb), :hash, :matcher, :visibility, :epoch, :start)"
            ),
            {
                "id": watch_id,
                "o": organisation_id,
                "p": person_id,
                "name": name,
                "filters": json.dumps(filters.canonical()),
                "hash": filters.hash(),
                "matcher": MATCHER,
                "visibility": visibility,
                "epoch": feed.state()["epoch"],
                "start": feed.high(),
            },
        )
        conn.execute(
            text(
                f"INSERT INTO {self._t(conn, 'watch_member')} (watch_id, person_id, email) VALUES (:w, :p, :e)"
            ),
            {"w": watch_id, "p": person_id, "e": email},
        )
        self.accounts._audit(
            conn,
            self.accounts._actor(conn, person_id),
            "watch.created",
            organisation=organisation_id,
            target=("watch", watch_id),
            context=context,
        )
        return self._view(
            self._watch(conn, person_id, organisation_id, watch_id) | {"my_email": email, "unread": 0}
        )

    def update(self, person_id: str, organisation_id: str, watch_id: str, data: dict, context=None) -> dict:
        with self.engine.begin() as conn:
            self.accounts._membership(conn, person_id, organisation_id)
            row = self._watch(conn, person_id, organisation_id, watch_id, owner=True, lock=True)
            if data.get("revision") is not None and data["revision"] != row["revision"]:
                raise AccountError(
                    "revision_conflict", 409, "This monitor changed meanwhile. Reload and try again."
                )
            limits = plan_limits(self.accounts.access(organisation_id, conn))
            changes: dict = {}
            detached = 0
            if "name" in data:
                name = " ".join(str(data["name"] or "").split())
                if not 1 <= len(name) <= 100:
                    raise AccountError(
                        "invalid_input", 400, "Give the monitor a name of 1 to 100 characters."
                    )
                changes["name"] = name
            feed = self._feed(conn)
            if "filters" in data and parse_filters(data["filters"]).hash() == row["filter_hash"]:
                # Sent back as they were kept: the monitor is as it was, under the rules it was saved by.
                data = {k: v for k, v in data.items() if k != "filters"}
            if "filters" in data:
                filters = listed(parse_filters(data["filters"]))
                # An authority the monitor already follows stays accepted: the monitor can be renamed, or
                # another authority dropped from it, after that one's last public record is gone.
                self._validate(feed, filters, stored_filters(row["filters"]))
                attached = self._t(conn, "webhook_endpoint_watch")
                if not hears_withdrawals(filters.canonical()):
                    # An endpoint keeps copies: it must hear when one is to be taken down (M11a).
                    if conn.scalar(
                        text(f"SELECT 1 FROM {attached} WHERE watch_id = :w AND paused_at IS NULL LIMIT 1"),
                        {"w": watch_id},
                    ):
                        raise AccountError("withdrawal_required", 409, KEEPS_WITHDRAWALS)
                else:
                    # The owner's own remedy for an attachment paused at the cutover: it is attached anew.
                    for endpoint_id in conn.scalars(
                        text(
                            f"DELETE FROM {attached} WHERE watch_id = :w AND paused_at IS NOT NULL"
                            " RETURNING endpoint_id"
                        ),
                        {"w": watch_id},
                    ).all():
                        conn.execute(
                            text(f"INSERT INTO {attached} (endpoint_id, watch_id) VALUES (:e, :w)"),
                            {"e": endpoint_id, "w": watch_id},
                        )
                if filters.hash() != row["filter_hash"]:
                    # New filters, new boundary: nothing earlier is rematched (SUB-03).
                    changes |= {
                        "filters": json.dumps(filters.canonical()),
                        "filter_hash": filters.hash(),
                        "matcher_revision": MATCHER,
                        "start_epoch": feed.state()["epoch"],
                        "start_revision": feed.high(),
                        "replay_from": None,
                        "replay_through": None,
                    }
            if "visibility" in data:
                self._check_channels(limits, "off", data["visibility"])
                changes["visibility"] = data["visibility"]
                if data["visibility"] == "private" and row["visibility"] != "private":
                    # What is private now reaches no address another member set up; its owner may attach it
                    # there again (KF-ORG-01). A delivery already queued is stopped when it is sent.
                    detached = conn.execute(
                        text(
                            f"DELETE FROM {self._t(conn, 'webhook_endpoint_watch')} x"
                            f" USING {self._t(conn, 'webhook_endpoint')} e WHERE e.id = x.endpoint_id"
                            " AND x.watch_id = :w AND e.created_by IS DISTINCT FROM :p"
                        ),
                        {"w": watch_id, "p": row["owner_person_id"]},
                    ).rowcount
            if "state" in data:
                if data["state"] not in ("active", "paused"):
                    raise AccountError("invalid_input", 400, "A monitor is active or paused.")
                if data["state"] != row["state"]:
                    changes["state"] = data["state"]
                    if data["state"] == "paused":
                        changes |= {
                            "paused_at": datetime.now(UTC),
                            "replay_from": None,
                            "replay_through": None,
                        }
                    else:
                        # Resuming continues from now, unless its owner asks to catch up (SUB-03); filters
                        # changed in the same edit start now all the same, as in an edit of their own (C12).
                        caught = (
                            self._catch_up(conn, feed, row | changes)
                            if data.get("catch_up") is True
                            else None
                        )
                        changes |= {
                            "paused_at": None,
                            "activated_at": datetime.now(UTC),
                            "start_epoch": feed.state()["epoch"],
                            "start_revision": feed.high(),
                            "replay_from": None,
                            "replay_through": None,
                        } | (caught or {})
            if "email" in data:
                self._set_email(conn, limits, row, person_id, data["email"])
            if changes:
                # A webhook's consent to receive this monitor's reviewed references was given for the
                # monitor as it was: an edit ends it, and it is asked again on the webhook (M11b-04).
                conn.execute(
                    text(
                        f"UPDATE {self._t(conn, 'webhook_endpoint_watch')} SET allow_reference_events = false,"
                        " consent_generation = DEFAULT, consented_url_revision = NULL, consented_url_hash = NULL,"
                        " consented_watch_revision = NULL WHERE watch_id = :w AND allow_reference_events"
                    ),
                    {"w": watch_id},
                )
                assignments = ", ".join(
                    f"{k} = CAST(:{k} AS jsonb)" if k == "filters" else f"{k} = :{k}" for k in changes
                )
                conn.execute(
                    text(
                        f"UPDATE {self._t(conn, 'watch')} SET {assignments}, revision = revision + 1,"
                        " updated_at = statement_timestamp() WHERE id = :id"
                    ),
                    changes | {"id": watch_id},
                )
                self.accounts._audit(
                    conn,
                    self.accounts._actor(conn, person_id),
                    "watch.updated",
                    organisation=organisation_id,
                    target=("watch", watch_id),
                    summary={
                        "fields": sorted(
                            k for k in changes if k in ("name", "filters", "visibility", "state")
                        )
                    },
                    context=context,
                )
            shown = self._view(
                self._watch(conn, person_id, organisation_id, watch_id)
                | self._mine(conn, watch_id, person_id)
            )
            return shown | ({"detached_webhooks": detached} if detached else {})

    def set_email(self, person_id: str, organisation_id: str, watch_id: str, email: str) -> None:
        """A member's own email for a watch they can see (their own, or a shared one)."""
        with self.engine.begin() as conn:
            self.accounts._membership(conn, person_id, organisation_id)
            row = self._watch(conn, person_id, organisation_id, watch_id)
            limits = plan_limits(self.accounts.access(organisation_id, conn))
            self._set_email(conn, limits, row, person_id, email)

    def _set_email(self, conn, limits, row, person_id, email):
        self._check_channels(limits, email, row["visibility"] if row["mine"] else "private")
        conn.execute(
            text(
                f"INSERT INTO {self._t(conn, 'watch_member')} (watch_id, person_id, email) VALUES (:w, :p, :e)"
                " ON CONFLICT (watch_id, person_id) DO UPDATE SET email = EXCLUDED.email"
            ),
            {"w": row["id"], "p": person_id, "e": email},
        )

    def delete(self, person_id: str, organisation_id: str, watch_id: str, context=None, *, revision=None):
        """Deleting removes the filters and matches at once (SUB-05: within 24 hours). ``revision``: the one
        the person confirmed; one edited since is not what they agreed to delete (R12)."""
        with self.engine.begin() as conn:
            self.accounts._membership(conn, person_id, organisation_id)
            row = self._watch(conn, person_id, organisation_id, watch_id, owner=True, lock=True)
            if revision not in (None, row["revision"]):
                raise AccountError(
                    "revision_conflict",
                    409,
                    f"“{row['name']}” changed since you opened this. Look at it again before you delete it.",
                )
            conn.execute(text(f"DELETE FROM {self._t(conn, 'watch')} WHERE id = :w"), {"w": watch_id})
            self.accounts._audit(
                conn,
                self.accounts._actor(conn, person_id),
                "watch.deleted",
                organisation=organisation_id,
                target=("watch", watch_id),
                context=context,
            )

    @staticmethod
    def _check_channels(limits, email, visibility):
        if email not in EMAIL:
            raise AccountError("invalid_input", 400, "Email is off, daily or weekly.")
        if email == "daily" and limits["digest"] != "daily":
            raise AccountError("limit_reached", 409, "Daily email comes with paid plans; weekly is included.")
        if visibility not in ("private", "organisation"):
            raise AccountError("invalid_input", 400, "A monitor is private or shared with the organisation.")
        if visibility == "organisation" and not limits["shared"]:
            raise AccountError(
                "limit_reached", 409, "Sharing monitors comes with the Small team plan and above."
            )

    def _mine(self, conn, watch_id, person_id):
        email = conn.scalar(
            text(f"SELECT email FROM {self._t(conn, 'watch_member')} WHERE watch_id = :w AND person_id = :p"),
            {"w": watch_id, "p": person_id},
        )
        return {"my_email": email or "off", "unread": 0}

    def _feed(self, conn) -> Feed:
        return Feed(conn, None)

    @staticmethod
    def _validate(feed: Feed, filters: Filters, kept: Filters | None = None):
        try:
            feed.validate(filters, kept)
        except FeedError as error:
            raise AccountError(
                error.code, 400, "One of the countries, records or other filters isn't available."
            ) from None

    # ---------- packs: several monitors made together (M11b-03) ----------
    def packs(self, person_id: str, organisation_id: str) -> dict:
        """What can be made together, read from the public catalogue as it is now: for each country with
        an authority that has public records, the country as a whole and each of its authorities. A list
        to choose from and nothing more: no monitor remembers the pack it came from."""
        with self.engine.connect() as conn:
            self.accounts._membership(conn, person_id, organisation_id)
            feed = self._feed(conn)
            countries = {j["id"]: j for j in feed.coverage()["jurisdictions"]}
            authorities = feed.authorities() if issuer_recorded() else {}
            # The public series of each country, where series can be followed. Nothing is counted.
            gazettes = (
                {c: list(series.public(conn, jurisdiction=c).values()) for c in countries}
                if series.serving()
                else {}
            )
            packs = []
            for country in sorted(
                {*authorities, *(c for c, found in gazettes.items() if found)} & set(countries),
                key=lambda c: countries[c]["name"],
            ):
                found = authorities.get(country, [])
                place = countries[country]["name"]
                whole = {
                    "name": f"{place}: every change"[:100],
                    "filters": {"jurisdiction": [country]},
                    "kind": "jurisdiction",
                    "public_works": countries[country]["works"],
                }
                each = [
                    {
                        "name": f"{a['name']} ({place})"[:100],
                        "filters": {"issuer": [a["id"]]},
                        "kind": "issuer",
                        "authority_kind": a["kind"],
                        "public_works": a["public_works"],
                    }
                    for a in found
                ]
                published_in = [
                    {
                        "name": f"{s['name']} ({place})"[:100],
                        "filters": {"collection": [s["id"]]},
                        "kind": "collection",
                        "series_kind": s["kind"],
                        "public_works": None,
                    }
                    for s in sorted(gazettes.get(country, []), key=lambda s: (s["name"], s["id"]))
                ]
                packs.append({"id": country, "name": place, "members": [whole, *each, *published_in]})
            offered = any(gazettes.values())
            started = series.windows(conn)["start"] if offered else None
            return {
                "packs": packs,
                "notice": PACK_NOTICE,
                "max_members": PACK_MEMBERS,
                # The fixed words on what following a series means, wherever one can be chosen.
                "series_notice": series.following(started and started["from_at"]) if offered else None,
            }

    def _pack(self, conn, person_id, organisation_id, raw) -> dict:
        """What making these monitors would do now: each as it would be saved, the one already held in
        its place, how many of the plan's monitors it takes, and the mark of exactly this answer."""
        if not isinstance(raw, list) or not 1 <= len(raw) <= PACK_MEMBERS:
            raise AccountError(
                "invalid_input", 400, f"Choose between 1 and {PACK_MEMBERS} monitors to create."
            )
        feed, lines, hashes = self._feed(conn), [], set()
        held = {
            r.filter_hash: {"id": r.id, "name": r.name}
            for r in conn.execute(
                text(
                    f"SELECT id, name, filter_hash FROM {self._t(conn, 'watch')} WHERE organisation_id = :o"
                    " AND (owner_person_id = :p OR visibility = 'organisation') ORDER BY created_at DESC"
                ),
                {"o": organisation_id, "p": person_id},
            )
        }
        for member in raw:
            if not isinstance(member, dict) or not set(member) <= {"name", "filters"}:
                raise AccountError("invalid_input", 400, "Choose what to monitor.")
            name = " ".join(str(member.get("name") or "").split())
            if not 1 <= len(name) <= 100:
                raise AccountError("invalid_input", 400, "Give each monitor a name of 1 to 100 characters.")
            filters = listed(parse_filters(member.get("filters")))
            if filters.hash() in hashes:
                raise AccountError("invalid_input", 400, "Two of those are the same monitor.")
            hashes.add(filters.hash())
            self._validate(feed, filters)
            lines.append({"name": name, "filters": filters.canonical(), "existing": held.get(filters.hash())})
        limit = plan_limits(self.accounts.access(organisation_id, conn))["watches"]
        used = conn.scalar(
            text(f"SELECT count(*) FROM {self._t(conn, 'watch')} WHERE organisation_id = :o"),
            {"o": organisation_id},
        )
        new = [[line["name"], line["filters"]] for line in lines if not line["existing"]]
        return {
            "members": lines,
            # Exactly what it takes of the plan: monitors already held are not made again, nor counted.
            "quota": {"limit": limit, "used": used, "needs": len(new), "left": limit - used - len(new)},
            "fits": used + len(new) <= limit,
            "consent": hashlib.sha256(json.dumps(new, sort_keys=True).encode()).hexdigest(),
            "notice": PACK_NOTICE,
        }

    def pack_preview(self, person_id: str, organisation_id: str, data: dict) -> dict:
        with self.engine.connect() as conn:
            self.accounts._membership(conn, person_id, organisation_id)
            return self._pack(conn, person_id, organisation_id, data.get("members"))

    def pack_create(self, person_id: str, organisation_id: str, data: dict, context=None) -> dict:
        """Make every monitor of the pack that is not already held, or none of them: only what was
        looked at (``consent``, from the preview), and only if all of it fits the plan."""
        email, visibility = data.get("email", "off"), data.get("visibility", "private")
        with self.engine.begin() as conn:
            self.accounts._membership(conn, person_id, organisation_id, lock=True)
            self._check_channels(plan_limits(self.accounts.access(organisation_id, conn)), email, visibility)
            found = self._pack(conn, person_id, organisation_id, data.get("members"))
            if data.get("consent") != found["consent"]:
                raise AccountError("pack_changed", 409, PACK_CHANGED)
            quota = found["quota"]
            if not quota["needs"]:
                raise AccountError("invalid_input", 400, PACK_HELD)
            if not found["fits"]:
                raise AccountError(
                    "limit_reached",
                    409,
                    f"This needs {quota['needs']} monitors and your plan has {quota['limit'] - quota['used']}"
                    " left. Choose fewer, or see Plan and limits for more.",
                )
            feed = self._feed(conn)
            made = [
                self._insert(
                    conn,
                    person_id,
                    organisation_id,
                    line["name"],
                    listed(parse_filters(line["filters"])),
                    email,
                    visibility,
                    feed,
                    context,
                )  # fmt: skip
                for line in found["members"]
                if not line["existing"]
            ]
            return {"watches": made, "quota": quota | {"used": quota["used"] + len(made), "needs": 0}}

    # ---------- preview and inbox ----------
    def preview(self, person_id: str, organisation_id: str, raw_filters, origin: str) -> dict:
        filters = listed(parse_filters(raw_filters))
        with self.engine.connect() as conn:
            self.accounts._membership(conn, person_id, organisation_id)
            feed = Feed(conn, None, origin, keyed=self.accounts.keyed(organisation_id, conn))
            self._validate(feed, filters)
            coverage = feed.coverage()
            started = series.windows(conn)["start"] if filters.collection else None
            events = [with_card(e) for e in feed.recent(filters)[:20]]
            return {
                "events": events,
                # What an empty or a non-empty preview may be taken to mean (changes.cards.coverage).
                "coverage": cards.coverage(len(events), coverage, list(filters.jurisdiction)),
                "feed_started_at": coverage["feed_started_at"],
                "jurisdictions": coverage["jurisdictions"],
                "notice": "A preview of recent changes. A watch notifies only changes after it starts.",
                # Each authority followed: its current name, its public records and its last change.
                "issuers": list(feed.issuers(filters.issuer).values()),
                "issuer_filter_since": coverage["issuer_filter_since"],
                "issuer_notice": issuer_notice(feed.state().get("issuer_since_at"))
                if filters.issuer
                else None,
                # Each series followed, as it is named now, and the fixed words on what following one means.
                "collections": list(series.public(conn, filters.collection).values()),
                "collection_filter_since": coverage["collection_filter_since"],
                "collection_notice": (
                    series.following(started and started["from_at"]) if filters.collection else None
                ),
                "withdrawal_notice": None if hears_withdrawals(filters.canonical()) else NO_WITHDRAWALS,
                # The kinds of change the monitor would tell of, written out, and what that means.
                "kinds": list(filters.type),
                "kinds_notice": FIXED_KINDS,
                "references_notice": REFERENCES_NOTICE if set(filters.type) & set(OPT_IN) else None,
            }

    def convert(self, person_id: str, organisation_id: str, search, origin: str) -> dict:
        """What a monitor made from a catalogue search would be, for the person to read before saving:
        the filters kept, those left out, how its matching differs from the search, and a preview.
        Nothing is saved, and what was left out is kept nowhere."""
        raw, dropped = from_search(search)
        found = self.preview(person_id, organisation_id, raw, origin)
        return found | {
            "filters": listed(parse_filters(raw)).canonical(),
            "dropped": dropped,
            "matching": SEARCH_MATCHING,
            "starts": SEARCH_STARTS,
            "keyword_limit": KEYWORD_LIMIT,
        }

    def _told(
        self,
        conn,
        person_id,
        organisation_id,
        origin,
        *,
        watch_id=None,
        unread=False,
        start=None,
        stopped=None,
    ):
        """The person's inbox items that may be told now, newest first, each with its event as served:
        (row, event). An item whose change is no longer public, whose series route is no longer honoured
        or whose keyword the change no longer shows is passed over, however many of them there are: the
        log is read in batches until the caller has what it asked for (W09). From ``start``, the place an
        earlier page ended, a change that page or one before it told is not told again under an older
        copy; where the reading stopped short of the end is left in ``stopped``."""
        params = {"p": person_id, "o": organisation_id}
        where = ""
        if watch_id:
            where += " AND w.id = :w"
            params["w"] = watch_id
        if unread:
            where += " AND r.inbox_item_id IS NULL"
        events = self.accounts.namespace.qualified(conn, "changes", "change_event")
        # A keyed organisation's inbox is told of withdrawals what a keyed caller is.
        keyed = self.accounts.keyed(organisation_id, conn)
        feed, visible, projected = Feed(conn, None, origin, keyed=keyed), _Visibility(conn), {}

        def read(more: str, given: dict) -> list:
            return (
                conn.execute(
                    text(
                        f"SELECT i.id AS item_id, i.matched_at, i.match_reasons, w.id AS watch_id, w.name AS watch_name,"
                        " w.filters AS watch_filters,"
                        f" r.read_at, e.* FROM {self._t(conn, 'inbox_item')} i"
                        f" JOIN {self._t(conn, 'watch')} w ON w.id = i.watch_id"
                        f" JOIN {events} e ON e.event_id = i.event_id AND e.event_revision = i.event_revision"
                        f" LEFT JOIN {self._t(conn, 'inbox_read')} r ON r.inbox_item_id = i.id AND r.person_id = :p"
                        " WHERE w.organisation_id = :o AND (w.owner_person_id = :p OR w.visibility = 'organisation')"
                        f"{where}{more}"
                    ),
                    params | given,
                )
                .mappings()
                .all()
            )

        def served(row) -> dict | None:
            """The row's event where it may be told now."""
            # What a monitor matched by a series is shown only while that route may still be told.
            if not series.stands(conn, row, row["watch_filters"], row["match_reasons"]):
                return None
            key = (row["event_id"], row["event_revision"])
            if key not in projected:
                projected[key] = feed.project(dict(row), visible)
            event = projected[key]
            # No longer public: gone from the inbox too. What it matched by keyword, only while the
            # change still shows the words it matched.
            return event if event is not None and keyword_stands(event, row["match_reasons"]) else None

        after, scanned = start, 0
        while scanned < INBOX_SCAN:
            rows = read(
                ("" if after is None else " AND (i.matched_at, i.id) < (:at, :after)")
                + " ORDER BY i.matched_at DESC, i.id DESC LIMIT :batch",
                {"batch": INBOX_BATCH} | ({} if after is None else {"at": after[0], "after": after[1]}),
            )
            earlier = set()
            if start is not None and rows:
                newer = read(
                    " AND (i.matched_at, i.id) >= (:at, :after) AND i.event_id = ANY(:events)",
                    {"at": start[0], "after": start[1], "events": [row["event_id"] for row in rows]},
                )
                earlier = {(r["event_id"], r["event_revision"]) for r in newer if served(r) is not None}
            for row in rows:
                if (row["event_id"], row["event_revision"]) in earlier:
                    continue
                if (event := served(row)) is not None:
                    yield row, event
            scanned += len(rows)
            if len(rows) < INBOX_BATCH:
                return
            after = (rows[-1]["matched_at"], rows[-1]["item_id"])
        if stopped is not None:
            stopped.append(after)

    def _unread(self, conn, person_id, organisation_id) -> tuple[dict[str, int], int]:
        """Each monitor's unread items that may be told now, and how many changes they are in all, one
        that several monitors matched counted once: the badge counts what the inbox would show, never an
        item of a record since held back (W09)."""
        counted: dict[str, int] = {}
        changes = set()
        for row, _ in self._told(conn, person_id, organisation_id, "", unread=True):
            counted[row["watch_id"]] = counted.get(row["watch_id"], 0) + 1
            changes.add((row["event_id"], row["event_revision"]))
        return counted, len(changes)

    def _places(self, conn, person_id, organisation_id, watch_id=None) -> list[str] | None:
        """The countries the person's monitors look at, or None where one of them names none."""
        params = {"p": person_id, "o": organisation_id, "w": watch_id}
        found = conn.scalars(
            text(
                f"SELECT filters FROM {self._t(conn, 'watch')} WHERE organisation_id = :o"
                " AND (owner_person_id = :p OR visibility = 'organisation')"
                " AND (CAST(:w AS text) IS NULL OR id = :w)"
            ),
            params,
        ).all()
        named = [f.get("jurisdiction") or [] for f in found]
        return sorted({j for places in named for j in places}) if named and all(named) else None

    def _catch_up(self, conn, feed, row) -> dict | None:
        """Where a resumed monitor starts so as to be told of its pause, seven days of it at most: what
        the matcher has passed is left for the worker to go over again (``replay_from`` to
        ``replay_through``), and what it has not is matched as any change is. None where nothing can be
        caught up: the monitor then continues from now. A change already told is not told twice."""
        if row["paused_at"] is None or row["start_epoch"] != feed.state()["epoch"]:
            return None
        # An hour more than the pause: what was committed just before it may not have been matched yet.
        since = max(row["paused_at"] - timedelta(hours=1), datetime.now(UTC) - CATCH_UP)
        events = self.accounts.namespace.qualified(conn, "changes", "change_event")
        before = conn.scalar(
            text(f"SELECT coalesce(max(publication_revision), 0) FROM {events} WHERE committed_at < :since"),
            {"since": since},
        )
        start = max(before, row["start_revision"])
        passed = conn.scalar(
            text(f"SELECT publication_revision FROM {self._t(conn, 'matcher_checkpoint')} WHERE epoch = :e"),
            {"e": row["start_epoch"]},
        )
        replay = passed is not None and passed > start
        return {
            "start_revision": start,
            "replay_from": start if replay else None,
            "replay_through": passed if replay else None,
        }

    def _delivery(self, conn, person_id, organisation_id) -> dict:
        """What stands between a change and the person, told apart from "no matches" (SUB-04): matching
        that is running late, monitors still catching up, and a last email that did not go."""
        through = conn.scalar(text(f"SELECT completed_through_at FROM {self._t(conn, 'matcher_checkpoint')}"))
        active, waiting = conn.execute(
            text(
                "SELECT count(*) FILTER (WHERE state = 'active'),"
                " count(*) FILTER (WHERE state = 'active' AND replay_from IS NOT NULL)"
                f" FROM {self._t(conn, 'watch')} WHERE organisation_id = :o"
                " AND (owner_person_id = :p OR visibility = 'organisation')"
            ),
            {"o": organisation_id, "p": person_id},
        ).one()
        # One email covers a person's monitors in every organisation: it is told of here only where a match
        # of one of theirs in this organisation fell in its window (KF-ORG-04, R11).
        email = (
            conn.execute(
                text(
                    f"SELECT cadence, outcome, window_end FROM {self._t(conn, 'digest')} d WHERE person_id = :p"
                    f" AND outcome <> 'claimed' AND EXISTS (SELECT 1 FROM {self._t(conn, 'watch_member')} m"
                    f" JOIN {self._t(conn, 'watch')} w ON w.id = m.watch_id WHERE m.person_id = :p"
                    " AND m.email = d.cadence AND w.organisation_id = :o"
                    " AND (w.owner_person_id = :p OR w.visibility = 'organisation')"
                    f" AND EXISTS (SELECT 1 FROM {self._t(conn, 'inbox_item')} i WHERE i.watch_id = w.id"
                    " AND i.matched_at >= d.window_start AND i.matched_at < d.window_end))"
                    " ORDER BY window_end DESC LIMIT 1"
                ),
                {"p": person_id, "o": organisation_id},
            )
            .mappings()
            .first()
        )
        late = bool(active) and (through is None or datetime.now(UTC) - through > MATCHING_LATE)
        return {
            "matched_through": through,
            "late": late,
            "catching_up": waiting,
            "email": dict(email) if email and email["outcome"] in ("failed", "uncertain") else None,
        }

    @staticmethod
    def _page(before) -> tuple | None:
        """The place in the inbox a page ended at: when its last item was matched, and its ID."""
        if before is None:
            return None
        try:
            at, item = str(before).split("~")
            at = datetime.fromisoformat(at)
            if at.tzinfo is None or not valid(item, "inb"):
                raise ValueError
        except ValueError:
            raise AccountError("invalid_input", 400, "That page of the inbox is not available.") from None
        return at, item

    def inbox(
        self, person_id, organisation_id, origin, *, watch_id=None, unread=False, limit=50, before=None
    ) -> dict:
        """A page of the inbox, newest first; ``next`` is what to send as ``before`` for the one after."""
        with self.engine.connect() as conn:
            self.accounts._membership(conn, person_id, organisation_id)
            if watch_id:
                self._watch(conn, person_id, organisation_id, watch_id)
            feed = Feed(conn, None, origin, keyed=self.accounts.keyed(organisation_id, conn))
            items, shown, stopped, last = [], {}, [], None
            for row, event in self._told(
                conn,
                person_id,
                organisation_id,
                origin,
                watch_id=watch_id,
                unread=unread,
                start=self._page(before),
                stopped=stopped,
            ):
                # A change that several monitors matched is one item, under the one that matched it
                # last, naming the others (`also`); it is read once every copy of it is.
                key = (row["event_id"], row["event_revision"])
                first = shown.get(key)
                if first is not None:
                    first["also"].append({"id": row["watch_id"], "name": row["watch_name"]})
                    first["read"] = first["read"] and row["read_at"] is not None
                    continue
                if len(items) == limit:
                    stopped[:] = [last]
                    break
                last = (row["matched_at"], row["item_id"])
                items.append(
                    {
                        "id": row["item_id"],
                        "watch": {"id": row["watch_id"], "name": row["watch_name"]},
                        "also": [],
                        "matched_at": row["matched_at"],
                        # What it matched, without what was kept to ask again (the words, the series).
                        "match_reasons": {
                            k: v
                            for k, v in (row["match_reasons"] or {}).items()
                            if k in ("matched", "matcher_revision")
                        },
                        "read": row["read_at"] is not None,
                        "event": with_card(event),
                    }
                )
                shown[key] = items[-1]
            # Shown with the inbox whether or not any email is sent: what its matches may be taken to mean.
            return {
                "items": items,
                "next": f"{stopped[0][0].isoformat()}~{stopped[0][1]}" if stopped else None,
                "coverage": cards.coverage(
                    len(items), feed.coverage(), self._places(conn, person_id, organisation_id, watch_id)
                ),
                "delivery": self._delivery(conn, person_id, organisation_id),
            }

    def mark_read(self, person_id, organisation_id, item_ids=None) -> None:
        with self.engine.begin() as conn:
            self.accounts._membership(conn, person_id, organisation_id)
            params = {"p": person_id, "o": organisation_id}
            only = ""
            if item_ids is not None:
                if (
                    not isinstance(item_ids, list)
                    or len(item_ids) > 500
                    or not all(valid(i, "inb") for i in item_ids)
                ):
                    raise AccountError("invalid_input", 400, "Choose up to 500 items.")
                # Every copy of the change, under whichever of the person's monitors: the inbox shows one.
                only, params["ids"] = (
                    " AND (i.event_id, i.event_revision) IN (SELECT event_id, event_revision"
                    f" FROM {self._t(conn, 'inbox_item')} j JOIN {self._t(conn, 'watch')} v ON v.id = j.watch_id"
                    " WHERE j.id = ANY(:ids) AND v.organisation_id = :o"
                    " AND (v.owner_person_id = :p OR v.visibility = 'organisation'))",
                    item_ids,
                )
            conn.execute(
                text(
                    f"INSERT INTO {self._t(conn, 'inbox_read')} (inbox_item_id, person_id) SELECT i.id, :p"
                    f" FROM {self._t(conn, 'inbox_item')} i JOIN {self._t(conn, 'watch')} w ON w.id = i.watch_id"
                    " WHERE w.organisation_id = :o AND (w.owner_person_id = :p OR w.visibility = 'organisation')"
                    f"{only} ON CONFLICT DO NOTHING"
                ),
                params,
            )

    # ---------- the person's email preferences ----------
    def preferences(self, person_id: str) -> dict:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    text(f"SELECT * FROM {self._t(conn, 'notification_pref')} WHERE person_id = :p"),
                    {"p": person_id},
                )
                .mappings()
                .first()
            )
        row = (
            dict(row)
            if row
            else {
                "timezone": "UTC",
                "daily_minute": 420,
                "weekly_day": 1,
                "email_on": True,
                "status_email": False,
                "bounced_at": None,
            }
        )
        return {
            "timezone": row["timezone"],
            "daily_time": f"{row['daily_minute'] // 60:02d}:{row['daily_minute'] % 60:02d}",
            "weekly_day": row["weekly_day"],
            "email_on": row["email_on"],
            "status_email": row["status_email"],
            "bounced": row["bounced_at"] is not None,
        }

    def set_preferences(self, person_id: str, data: dict) -> dict:
        current = self.preferences(person_id)
        merged = current | {
            k: v
            for k, v in data.items()
            if k in ("timezone", "daily_time", "weekly_day", "email_on", "status_email")
        }
        try:
            ZoneInfo(str(merged["timezone"]))
        except (ZoneInfoNotFoundError, ValueError):
            raise AccountError("invalid_input", 400, "Choose a time zone from the list.") from None
        clock = TIME.match(str(merged["daily_time"]))
        if not clock:
            raise AccountError("invalid_input", 400, "Give the time as HH:MM.")
        day = merged["weekly_day"]
        if not isinstance(day, int) or isinstance(day, bool) or not 1 <= day <= 7:
            raise AccountError("invalid_input", 400, "Choose a day of the week.")
        if not isinstance(merged["email_on"], bool) or not isinstance(merged["status_email"], bool):
            raise AccountError("invalid_input", 400, "Email is on or off.")
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    f"INSERT INTO {self._t(conn, 'notification_pref')} (person_id, timezone, daily_minute, weekly_day,"
                    " email_on, status_email) VALUES (:p, :tz, :m, :d, :on, :status) ON CONFLICT (person_id) DO UPDATE SET timezone ="
                    " EXCLUDED.timezone, daily_minute = EXCLUDED.daily_minute, weekly_day = EXCLUDED.weekly_day,"
                    " email_on = EXCLUDED.email_on, status_email = EXCLUDED.status_email, bounced_at = CASE WHEN EXCLUDED.email_on THEN NULL ELSE"
                    f" {self._t(conn, 'notification_pref')}.bounced_at END, updated_at = statement_timestamp()"
                ),
                {
                    "p": person_id,
                    "tz": merged["timezone"],
                    "m": int(clock[1]) * 60 + int(clock[2]),
                    "d": day,
                    "on": merged["email_on"],
                    "status": merged["status_email"],
                },
            )
        return self.preferences(person_id)

    # ---------- what the mail provider reports (bounces and complaints) ----------
    def mail_event(self, kind: str, addresses: list[str]) -> int:
        """A permanent bounce stops digests until the person turns email on again (SUB-05); a spam
        complaint unsubscribes them. Returns how many people it applied to."""
        if kind not in ("bounce", "complaint") or not addresses:
            return 0
        with self.engine.begin() as conn:
            people = conn.scalars(
                text(f"SELECT id FROM {self._t(conn, 'person')} WHERE lower(email) = ANY(:a)"),
                {"a": [a.strip().lower() for a in addresses if isinstance(a, str)][:50]},
            ).all()
            for person_id in people:
                conn.execute(
                    text(
                        f"INSERT INTO {self._t(conn, 'notification_pref')} (person_id, email_on, bounced_at) VALUES"
                        " (:p, :on, :b) ON CONFLICT (person_id) DO UPDATE SET email_on = EXCLUDED.email_on AND"
                        f" {self._t(conn, 'notification_pref')}.email_on, bounced_at = coalesce(EXCLUDED.bounced_at,"
                        f" {self._t(conn, 'notification_pref')}.bounced_at), updated_at = statement_timestamp()"
                    ),
                    {
                        "p": person_id,
                        "on": kind == "bounce",
                        "b": datetime.now(UTC) if kind == "bounce" else None,
                    },
                )
            return len(people)

    # ---------- unsubscribe (no session: the token is the credential) ----------
    def issue_token(self, conn, person_id: str, watch_id: str | None) -> str:
        token = secrets.token_urlsafe(32)
        conn.execute(
            text(
                f"INSERT INTO {self._t(conn, 'unsubscribe_token')} (token_hash, person_id, watch_id) VALUES (:h, :p, :w)"
            ),
            {"h": token_hash(token), "p": person_id, "w": watch_id},
        )
        return token

    def _token(self, conn, token: str):
        if not isinstance(token, str) or not 20 <= len(token) <= 100:
            return None
        return (
            conn.execute(
                text(
                    f"SELECT t.person_id, t.watch_id, w.name AS watch_name FROM {self._t(conn, 'unsubscribe_token')} t"
                    f" LEFT JOIN {self._t(conn, 'watch')} w ON w.id = t.watch_id"
                    " WHERE t.token_hash = :h AND t.expires_at > statement_timestamp()"
                ),
                {"h": token_hash(token)},
            )
            .mappings()
            .first()
        )

    def describe_unsubscribe(self, token: str) -> dict:
        """What the link would stop. Changes nothing (link scanners open links)."""
        with self.engine.connect() as conn:
            row = self._token(conn, token)
        if row is None:
            raise AccountError(
                "not_found", 404, "We couldn't verify this link. Sign in to change your email settings."
            )
        return {"scope": "watch" if row["watch_id"] else "all", "watch_name": row["watch_name"]}

    def unsubscribe(self, token: str) -> dict:
        with self.engine.begin() as conn:
            row = self._token(conn, token)
            if row is None:
                raise AccountError(
                    "not_found", 404, "We couldn't verify this link. Sign in to change your email settings."
                )
            if row["watch_id"]:
                conn.execute(
                    text(
                        f"UPDATE {self._t(conn, 'watch_member')} SET email = 'off' WHERE watch_id = :w AND person_id = :p"
                    ),
                    {"w": row["watch_id"], "p": row["person_id"]},
                )
            else:
                conn.execute(
                    text(
                        f"INSERT INTO {self._t(conn, 'notification_pref')} (person_id, email_on) VALUES (:p, false)"
                        " ON CONFLICT (person_id) DO UPDATE SET email_on = false, updated_at = statement_timestamp()"
                    ),
                    {"p": row["person_id"]},
                )
        return {"scope": "watch" if row["watch_id"] else "all", "watch_name": row["watch_name"], "done": True}
