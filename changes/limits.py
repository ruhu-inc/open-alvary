"""The limits of the change feed, monitors, digests and webhooks, in one place (D19).

What a plan allows is not here: that is accounts/tiers.json. A module takes the names it uses, so a test
changes the one it means."""

from datetime import timedelta

# --- the feed (changes.feed) ---
CAP = 50  # values per filter dimension
SCAN_BUDGET = 2000  # positions one request may scan
CURSOR_SECONDS = 15 * 60
FEED_ENTRIES, FEED_DAYS = 50, 90  # Atom and RSS

# --- monitors and their inbox (changes.watches) ---
PACK_MEMBERS = 50
KEYWORD_LIMIT = 200  # characters
# The inbox is read in batches of this many items, and at most this many in one read: an item that may no
# longer be told is passed over, so a read looks past them for what it was asked for.
INBOX_BATCH, INBOX_SCAN = 200, 5000
CATCH_UP = timedelta(days=7)  # how much of a pause a resumed monitor may be told of
# Matching runs every few minutes: later than this, an empty inbox may only mean it has not run.
MATCHING_LATE = timedelta(hours=1)
SERIES_OFF_SHOWN_DAYS = 30  # how long a monitor says it was paused, once the filter by series is back

# --- matching (changes.worker) ---
BATCH, PER_RUN = 500, 10_000
LAG_WARNING = timedelta(minutes=30)

# --- digests (changes.digests) ---
PER_EMAIL = 50
LEASE_SECONDS = 300  # longer than one run of the worker's job
MAX_ATTEMPTS = 3
# How long the same email may be sent again under its key: well inside the 24 hours the provider keeps
# an idempotency key. Past it, a window that may have been sent is never sent again.
HORIZON = timedelta(hours=12)

# --- webhooks (changes.webhooks) ---
TIMEOUT = 10.0  # seconds for the whole delivery, and for each phase within it
TEST_TIMEOUT = 5.0  # seconds for the whole of a test someone is waiting for in the console
MAX_BODY = 64 * 1024
MAX_ANSWER = 8 * 1024
RETRIES = (60, 300, 1800, 7200, 28800)  # after attempts 1-5; terminal at 24 h
TERMINAL = timedelta(hours=24)
FAILING_AFTER, PAUSE_AFTER = 3, 20  # consecutive failed attempts
OVERLAP = timedelta(hours=24)  # an old secret keeps signing after a rotation
VERIFY_PER_HOUR, REPLAYS_PER_HOUR = 5, 10
TESTS_PER_ENDPOINT, TESTS_PER_ORGANISATION = 10, 20
DELIVERIES_PER_RUN = 100
# At most this many of a run's deliveries for one organisation: a burst for one never holds up the rest,
# and one organisation cannot spend the whole of every run.
DELIVERIES_PER_ORGANISATION = 50
BUDGET = 150.0  # seconds one run may spend on deliveries
# And at most this much of that time on one organisation's: its endpoints may all be silent (KR-ORG-03).
ORGANISATION_SECONDS = 50.0
