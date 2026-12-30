"""The assistant as the console's API offers it: who may ask, how much, and the events as lines of JSON."""

from __future__ import annotations

import hmac
import json
import os
import secrets
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime

from accounts import keys
from accounts.assistant import Allowance, public_usage
from accounts.store import AccountError
from api.ask.answer import answer
from api.ask.library import JURISDICTIONS, SiteLibrary, StoreLibrary
from api.ask.model import Model, Spend

MAX_QUESTION, MAX_TURNS, MAX_ANSWER = 2000, 6, 12_000
MAX_SOURCES = 24
BUSY_SECONDS = 180  # an answer that never ended (a closed browser) stops counting after this
AT_ONCE = 2  # a person's answers at one time: one that was stopped takes a moment to end


def _wrong(message: str) -> AccountError:
    return AccountError("invalid_input", 400, message)


def _names_a_source(s: object) -> bool:
    return (
        isinstance(s, dict)
        and type(s.get("n")) is int
        and 1 <= s["n"] <= MAX_SOURCES
        and not set(s) - {"n", "source_id", "anchor_id", "part"}
        and all(isinstance(s.get(k), str) and 0 < len(s[k]) <= 300 for k in ("source_id", "anchor_id"))
        and type(s.get("part", 0)) is int
        and s.get("part", 0) >= 0
    )


def read(sent: dict) -> tuple[str, str, list[dict]]:
    question, jurisdiction, history = sent.get("question"), sent.get("jurisdiction"), sent.get("history", [])
    if not isinstance(question, str) or not question.strip():
        raise _wrong("Write a question first.")
    if not any(c.isprintable() and not c.isspace() for c in question) or "\x00" in question:
        raise _wrong("Write a question first.")
    try:
        question.encode()
    except UnicodeError:
        raise _wrong("The question could not be read. Please type it again.") from None
    if len(question) > MAX_QUESTION:
        raise _wrong(f"Keep the question under {MAX_QUESTION:,} characters.")
    if not isinstance(jurisdiction, str) or jurisdiction not in JURISDICTIONS:
        raise _wrong("Choose a jurisdiction from the list.")
    if not isinstance(history, list) or len(history) > MAX_TURNS:
        raise _wrong("The conversation could not be read. Start a new one.")
    turns = []
    for t in history:
        if not isinstance(t, dict) or not all(isinstance(t.get(k), str) for k in ("question", "answer")):
            raise _wrong("The conversation could not be read. Start a new one.")
        if len(t["question"]) > MAX_QUESTION or len(t["answer"]) > MAX_ANSWER:
            raise _wrong("This conversation is too long. Start a new one.")
        cited = t.get("sources", [])
        if not isinstance(cited, list) or len(cited) > MAX_SOURCES or not all(map(_names_a_source, cited)):
            raise _wrong("The conversation could not be read. Start a new one.")
        turns.append({"question": t["question"], "answer": t["answer"], "sources": cited})
    return question.strip(), jurisdiction, turns


class Assistant:
    """``daily_dollars`` is a stop for the whole service, so a fault cannot run up a bill: what the database
    counts today over every copy, including work on failed answers. A plan's monthly
    allowance is accounts.assistant's: ``allowance``, when given, is asked first and told what each answer cost."""

    def __init__(self, library, model, daily_dollars: float = 2.0, *, history_key: bytes | None = None):
        self._history_key = history_key or secrets.token_bytes(32)
        self.library, self.model, self.daily_dollars = library, model, daily_dollars
        self._lock, self._busy = threading.Lock(), {}
        self._day, self._spent = "", 0.0

    @classmethod
    def from_environment(cls, catalogue) -> Assistant | None:
        """Reads ``catalogue``, the service's own, unless ALVARY_ASK_LIBRARY names an OpenAlvary to read."""
        key = os.getenv("OPENAI_API_KEY")
        if os.getenv("ALVARY_ASK") != "1" or not key:
            return None
        elsewhere = os.getenv("ALVARY_ASK_LIBRARY")
        library = SiteLibrary(elsewhere) if elsewhere else StoreLibrary(catalogue)
        # The console already shares a secret across service instances. Derive a
        # separate key for authenticating turns without retaining conversations.
        signing = keys.secret_hash("ask/turn/v1") if os.getenv("ALVARY_KEY_PEPPER") else None
        return cls(
            library, Model(key), float(os.getenv("ALVARY_ASK_DAILY_DOLLARS", "2")), history_key=signing
        )

    def ask(self, person_id: str, sent: dict, allowance: Allowance | None = None) -> Iterator[bytes]:
        question, jurisdiction, history = read(sent)
        organisation = allowance.check(person_id, sent.get("organisation")) if allowance else None

        def proof(turn: dict) -> str:
            payload = json.dumps(
                [person_id, organisation, jurisdiction, turn], sort_keys=True, separators=(",", ":")
            )
            return hmac.digest(self._history_key, payload.encode(), "sha256").hex()

        for turn, original in zip(history, sent.get("history", []), strict=True):
            tag = original.get("proof")
            if not isinstance(tag, str) or not tag.isascii() or not hmac.compare_digest(proof(turn), tag):
                raise _wrong("This conversation could not be verified. Start a new one.")
        counted = allowance.spent_today() if allowance else 0.0

        with self._lock:
            now, today = time.monotonic(), datetime.now(UTC).date().isoformat()
            if today != self._day:
                self._day, self._spent = today, 0.0
            if max(self._spent, counted) >= self.daily_dollars:
                raise AccountError(
                    "daily_limit", 429, "Ask has reached its limit for today. Try again tomorrow.", 3600
                )
            running = [at for at in self._busy.get(person_id, []) if now - at < BUSY_SECONDS]
            if len(running) >= AT_ONCE:
                raise AccountError("already_answering", 429, "Your last question is still being answered.", 5)
            self._busy[person_id] = [*running, now]

        def release(dollars):
            with self._lock:
                if self._day == today:
                    self._spent += dollars
                left = [at for at in self._busy.pop(person_id, []) if at != now]
                if left:
                    self._busy[person_id] = left

        try:
            reservation = (
                allowance.reserve(person_id, organisation, self.daily_dollars)
                if isinstance(allowance, Allowance)
                else None
            )
        except Exception:
            release(0)
            raise

        def settle(dollars, charge):
            if reservation:
                return allowance.record(
                    person_id, organisation, dollars, reservation=reservation, charge=charge
                )
            if allowance and charge:
                return allowance.record(person_id, organisation, dollars)
            return None

        stream = self._run(question, jurisdiction, history, settle, release, proof)
        next(stream)  # Enter the finally block even if sending the headers fails.
        return stream

    def _run(self, question, jurisdiction, history, settle, release, proof) -> Iterator[bytes]:
        spend, settled = Spend(), False
        events = answer(self.library, self.model, spend, question, history, jurisdiction)
        stopped = False
        sources, words = [], []
        try:
            yield b""
            for event in events:
                left = None
                if event["type"] == "sources":
                    sources = event["items"]
                elif event["type"] == "text":
                    words.append(event["text"])
                elif event["type"] == "done" and event["status"] == "ok":
                    cited = [
                        {k: s[k] for k in ("n", "source_id", "anchor_id", "part")}
                        for s in sources
                        if s["n"] in event["cited"]
                    ]
                    event["proof"] = proof(
                        {"question": question, "answer": "".join(words)[:MAX_ANSWER], "sources": cited}
                    )
                if event["type"] in ("done", "error"):
                    settled = True
                    left = settle(spend.dollars, event.get("status") in ("ok", "cut_short"))
                yield (json.dumps(event, ensure_ascii=False) + "\n").encode()
                if left:
                    yield (json.dumps({"type": "usage", "usage": public_usage(left)}) + "\n").encode()
        except GeneratorExit:
            stopped = True
            raise
        finally:
            try:
                events.close()  # collect partial model usage before accounting
                if not settled:
                    settle(spend.dollars, stopped and spend.dollars > 0)
            finally:
                release(spend.dollars)
