"""What the changes recorded on a law mean for its status (amendment chains, owner 2027-01-01).

- A law with a current change recorded on it, or on words it put into another law, is not one that "no
  later law changes".
- Amended sections leave a law in force. Where some sections are repealed a person is asked to consider
  "Partly in force".
- Where every section is repealed, readers see "Not yet checked" until a person checks the status again;
  the earlier check stays in the history. A check that already says the law has ceased stands.

Only reviewed changes that have taken effect count for repeals: one waiting on a date, or on a condition,
does not."""

from datetime import date

from workbench import law_links
from workbench.editorial import histories, provisions_of, text_for
from workbench.status import CEASED

# The status readers see meanwhile (operations.publish.published_status): nothing said of the law.
UNSETTLED = {
    "legal_status": "unknown",
    "as_of": None,
    "note": None,
    "evidence_url": None,
    "no_changes_found_as_of": None,
}


def current(revisions: list[dict], known: dict) -> dict[str, dict]:
    """The changes that stand: not rejected, and not replaced by a reviewed one."""
    heads = law_links.apply({i: h for i, (h, *_) in histories(revisions, "event_id").items()}, known)
    replaced = {h["event"].get("supersedes") for h in heads.values() if h["status"] == "reviewed"}
    return {
        i: h
        for i, h in heads.items()
        if h["status"] != "rejected" and i not in replaced and (h["event"].get("change") or {}).get("effect")
    }


def touches(event: dict, work: str) -> bool:
    return event.get("affected_work") == work or (event["change"].get("put_in_by") or {}).get("work") == work


def of_work(store, work: str) -> list[dict]:
    """The current changes to a law's words, or to words it put into another law."""
    known = law_links.heads(store.law_link_revisions())
    rows = store.legal_events_concerning(work, law_links.matched_events(work, known))
    return [h for h in current(rows, known).values() if touches(h["event"], work)]


def repeals(heads: list[dict], work: str, today: date | None = None) -> tuple[bool, set[str], object]:
    """The reviewed repeals of a law that have taken effect: whether one is of the whole law, the
    provisions repealed, and when the last was reviewed."""
    day, whole, named, last = (today or date.today()).isoformat(), False, set(), None
    for head in heads:
        event = head["event"]
        if head["status"] != "reviewed" or event["change"]["effect"] != "repealed":
            continue
        if (event.get("date_from") or "") > day or (event.get("date_to") or "9999") < day:
            continue
        if event.get("conditions") and not event.get("date_from"):
            continue
        if event.get("affected_work") == work:
            whole = whole or event["scope"] == "whole"
            named |= set(event.get("locators") or [])
        else:
            named.add(event["change"]["put_in_by"]["locator"])
        last = max(last, head["created_at"]) if last else head["created_at"]
    return whole, named, last


def sections(provisions: list[dict]) -> list[str]:
    """A law's sections, articles, regulations or rules: what "every section" counts."""
    return [
        p["locator"]
        for p in provisions
        if "__" not in p["locator"] and p["locator"].split("_")[0] in ("sec", "art", "reg", "rule")
    ]


def standing(heads: list[dict], work: str, provisions, today: date | None = None) -> dict:
    """{"repealed", "sections", "all", "since"}. ``provisions``: called only where something is repealed."""
    whole, named, last = repeals(heads, work, today)
    if last is None:
        return {"repealed": 0, "sections": 0, "all": False, "since": None}
    own = sections(provisions())
    gone = own if whole else [s for s in own if s in named]
    return {
        "repealed": len(gone),
        "sections": len(own),
        "all": whole or bool(own) and len(gone) == len(own),
        "since": last,
    }


def unsettled(checked: dict | None, found: dict) -> bool:
    """Whether the checked status no longer answers for the law: every section was repealed since."""
    if not found["all"]:
        return False
    return not checked or (checked["legal_status"] not in CEASED and checked["created_at"] < found["since"])


def works_unsettled(store, library, statuses: dict[str, dict], works) -> set[str]:
    """Of the given works, those readers are told are "Not yet checked" (``unsettled``). A text is built
    only for a work with a repeal recorded; one that cannot be read leaves its status as it is."""
    known = law_links.heads(store.law_link_revisions())
    by_work: dict[str, list[dict]] = {}
    for head in current(store.legal_event_revisions(), known).values():
        event = head["event"]
        if head["status"] != "reviewed" or event["change"]["effect"] != "repealed":
            continue
        for work in {event.get("affected_work"), (event["change"].get("put_in_by") or {}).get("work")}:
            if work in works:
                by_work.setdefault(work, []).append(head)
    if not by_work:
        return set()
    documents: dict[str, str] = {}
    for d in library.documents():
        documents.setdefault(d.get("work") or d["id"], d["id"])
    out = set()
    for work, heads in by_work.items():
        try:
            found = standing(
                heads, work, lambda w=work: provisions_of(text_for(store, library, library.act(documents[w])))
            )
        except Exception as error:  # noqa: BLE001 - one unreadable text never stops a publishing run
            print(f"{work}: whether every section is repealed was not worked out ({type(error).__name__})")
            continue
        if unsettled((statuses.get(work) or {}).get("checked"), found):
            out.add(work)
    return out
