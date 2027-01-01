"""Changes to a law the workbench does not hold (amendment chains, owner 2027-01-01).

A later Act often changes words an earlier Act put into a main law that is not here. Such a change names
the main law as cited and the section as cited ("s. 39A(2)"), never a guessed record id. This module keeps
what people decide about those names, beside the events and never in them, so a decision can be undone and
every change keeps its id:

- two names for one law are **joined** by a person;
- when the law is added, a person **matches** the name to it, placing each waiting change in its text, and
  another account confirms; a match can be **undone**, and the changes wait again.

A place answers for the change as it stood when it was placed (``digest``): one edited since, or recorded
since, waits until it is placed too. ``apply`` gives the events as they then read: the matched law as their
affected work. An "in this text?" answer is bound to that reading (workbench.inclusion.legal_digest), so it
stops counting when the match is undone.
"""

import re
import unicodedata

from workbench import inclusion

LEADING = re.compile(r"^the\s+")
CHAPTER = re.compile(
    r"\b(?:cap|chapter|no|act no|law no)\b\.?\s*[0-9]+[a-z]?\b|\b(?:1[89]|20)[0-9]{2}\b|\bof\s*$"
)
SECTION_WORD = re.compile(r"^(?:sections?|ss?|articles?|arts?|regulations?|regs?|rules?|r)\b\.?\s*", re.I)


def plain(name: str) -> str:
    """A law's name for comparing: lower case, no accents or punctuation, no leading "the"."""
    text = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode().lower()
    return LEADING.sub("", " ".join(re.findall(r"[a-z0-9]+", text.replace("&", " and ").replace("'", ""))))


def base(name: str) -> str:
    """A law's name without its chapter, number or year: what two records of one law still share."""
    return " ".join(CHAPTER.sub(" ", plain(name)).split())


def key_of(jurisdiction: str | None, citation: str) -> str:
    return f"{(jurisdiction or '').lower()}:{plain(citation)}"[:400]


def cited(provision: str) -> str:
    """A section as cited, for comparing: "s. 39A (2)" and "Section 39A(2)" are "39a(2)"."""
    return re.sub(r"\s+|\.$", "", SECTION_WORD.sub("", str(provision).strip())).lower()


def covers(outer: str, inner: str) -> bool:
    """Whether a section as cited is, or holds, another: 39A holds 39A(2), and never 39AB."""
    a, b = cited(outer), cited(inner)
    return bool(a) and (b == a or b.startswith(a + "("))


def places(provisions: list[dict]) -> dict[str, str | None]:
    """Each provision's locator by how it is cited; None where a text gives two the same number."""
    labels = {p["locator"]: (p.get("label") or "") for p in provisions}
    out: dict[str, str | None] = {}
    for locator in labels:
        parts = locator.split("__")
        if not re.match(r"(?:sec|art|reg|rule)_", parts[0]):
            continue
        name = ""
        for n in range(1, len(parts) + 1):
            label = cited(labels.get("__".join(parts[:n])) or "").rstrip(".")
            if not label:
                name = ""
                break
            name += label
        if name:
            out[name] = None if name in out else locator
    return out


def heads(rows: list[dict]) -> dict[str, dict]:
    """What is decided of each name: {key: {"revision", "joined", "live", "pending", "history"}}. ``live``:
    the confirmed match; ``pending``: one waiting for another account. ``rows``: oldest first."""
    out: dict[str, dict] = {}
    for row in rows:
        item = out.setdefault(
            row["key"], {"revision": 0, "joined": None, "live": None, "pending": None, "history": []}
        )
        item["revision"] = row["revision"]
        item["history"].insert(0, row)
        if row["action"] == "join":
            item["joined"] = row["target"]
        elif row["action"] == "separate":
            item["joined"] = None
        elif row["action"] == "match":
            if row["status"] == "proposed":
                item["pending"] = row
            elif row["status"] == "reviewed":
                item["live"], item["pending"] = row, None
            else:
                item["pending"] = None
        elif row["action"] == "undo":
            item["live"] = item["pending"] = None
    return out


def root(key: str, known: dict[str, dict]) -> str:
    """The name a name is joined to, followed to the end."""
    seen = set()
    while key not in seen:
        seen.add(key)
        to = (known.get(key) or {}).get("joined")
        if not to:
            return key
        key = to
    return min(seen)  # a circle is refused when saved


def missing_key(event: dict) -> str | None:
    """The name a change waits under, or None when it names its law by record."""
    return None if event.get("affected_work") else (event.get("change") or {}).get("affected_key")


def resolved(event_id: str, event: dict, known: dict[str, dict]) -> dict:
    """The event as it reads once its law is matched, or the event itself."""
    key = missing_key(event)
    live = (known.get(root(key, known)) or {}).get("live") if key else None
    place = (live["sections"] or {}).get(event_id) if live else None
    if not place or place.get("digest") != inclusion.legal_digest(event):
        return event
    change = dict(event["change"])
    out = {**event, "affected_work": live["target"], "change": change}
    if place.get("locators"):
        out["locators"] = list(place["locators"])
        change.pop("affected_provision", None)
    elif place.get("insert_after"):
        change["insert_after"] = place["insert_after"]
        change.pop("affected_provision", None)
    return out


def apply(revisions: dict[str, dict], known: dict[str, dict]) -> dict[str, dict]:
    """Each event's latest revision with its law matched."""
    out = {}
    for event_id, head in revisions.items():
        event = resolved(event_id, head["event"], known)
        out[event_id] = head if event is head["event"] else {**head, "event": event}
    return out


def matched_events(work: str, known: dict[str, dict]) -> set[str]:
    """The events a confirmed match places in a law: what its own list adds to those recorded on it."""
    return {
        event_id
        for item in known.values()
        if item["live"] and item["live"]["target"] == work
        for event_id in item["live"]["sections"] or {}
    }
