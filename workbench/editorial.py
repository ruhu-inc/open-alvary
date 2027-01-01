"""Legal events and amendment instructions recorded in the workbench (CPR-02, CPR-03).

Both are editorial assertions about a work, kept beside its text and shared by its language versions,
like its details. Each save is a new revision; nothing is updated in place.

Events: proposed from the work's text as it now stands, by the patterns operations.events uses on
published text, or added by hand. The editor gives the type, the scope (the whole work or chosen
provisions), the date and its precision or a condition, the evidence (the provision that says so and
its words) and the affected work, which defaults to this one. A reviewer may propose and edit; an
approver marks an event reviewed, which records who and when, or rejects it, in its approval pass
(owner, 2026-12-10: Review → Approval; an approver-only account included, which needs no claim for
it). The reviewed events export as an operations.events EventFile for
``python -m operations.events publish``.

Instructions: an amending work's consolidation instructions for the work it amends
(workbench.consolidation): operation, target locator, units or words, effective date, and the amending
provision's locator and citation. An editor reviews each; a second editor, someone else, confirms it
unchanged (EDT-04: two editors). Only then does it export, as ``{"instructions": [...]}`` for the
amended work, for ``python -m workbench.consolidation build``.
"""

import re
import uuid
from datetime import UTC, datetime
from typing import get_args

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from operations.events import EVENT_ID, EVENT_TYPES, EventFile, EventIn, in_a_circle, propose_from
from workbench import auth, claims, content, inclusion, law_links, publication, record_view
from workbench.consolidation import Instruction
from workbench.store import Conflict

# Each status and the role that may record it.
EVENT_STATUSES = {"proposed": "reviewer", "reviewed": "approver", "rejected": "approver"}
INSTRUCTION_STATUSES = {
    "proposed": "reviewer",
    "reviewed": "reviewer",
    "second_reviewed": "approver",
    "rejected": "approver",
}
PRECISIONS = ("day", "month", "year", "unknown")
OPERATIONS = ("substitute", "insert", "repeal", "renumber", "amend_words")
NOT_PROVISIONS = {"document", "contents", "contents_entry"}  # left out of the provision picker
INSTRUCTION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}")
PLACEHOLDER_URL = "https://example.invalid/"  # stands in for a proposal's missing evidence address
AGENT_WRITE_REFUSED = "Agent accounts may not change legal events, amendment instructions, or citations."
AGENT_EVENT_REFUSED = (
    "Agent accounts may propose legal events and changes, not review, reject or edit a reviewed one."
)

# "Changes to this law" (legal-status plan, Phase 1, 2026-12-06): what an amending law does to the words
# of the law it changes (Akoma Ntoso's textual modifications), kept beside the event in its "change". It is
# the workbench's for now: the events file leaves it out, and an insertion, whose new provision is not in
# the published text, is not exported until publishing can place it (Phase 2).
TEXTUAL_EFFECTS = ("substituted", "inserted", "repealed", "words_amended", "renumbered")
EFFECT_TYPE = {"repealed": "repealed"}  # each other textual change is an "amended" event
IN_THIS_TEXT = ("yes", "no", "partly", "unknown")
MAX_BATCH = 200
MOST_WORDS = 20_000  # characters of the amending law's words with one change, as the database allows (0097)
MOST_WORD_BYTES = 40_000  # so that one change always fits an MCP answer
SHA256 = re.compile(r"[0-9a-f]{64}")
JSON_BODY = Body(...)


def histories(rows: list[dict], key: str) -> dict[str, list[dict]]:
    """Each item's revisions, newest first, the items in the order they were first recorded."""
    out: dict[str, list[dict]] = {}
    for row in rows:
        out.setdefault(row[key], []).insert(0, row)
    return out


def head_of(rows: list[dict], key: str, item: str) -> dict | None:
    """An item's latest revision, if it has any."""
    revisions = histories(rows, key).get(item)
    return revisions[0] if revisions else None


def problems(error: ValidationError) -> str:
    """A validation error, one short sentence per problem."""
    return "; ".join(
        f"{'.'.join(str(part) for part in e['loc']) + ': ' if e['loc'] else ''}"
        f"{e['msg'].removeprefix('Value error, ')}"
        for e in error.errors()
    )


def _clean(value) -> str | None:
    return " ".join(str(value).split()) or None if value is not None else None


def _words(value) -> str | None:
    """The amending law's words, their lines kept. Refused when too long: words cut short would read as the
    whole of what the law now says."""
    if value is None:
        return None
    lines = [" ".join(line.split()) for line in str(value).splitlines()]
    words = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if len(words) > MOST_WORDS or len(words.encode()) > MOST_WORD_BYTES:
        raise ValueError(
            f"the amending words are too long ({len(words):,} characters; at most {MOST_WORDS:,}): "
            "enter each section as its own change"
        )
    return words or None


# --- legal events (CPR-02) ---------------------------------------------------------------------------


def event_fields(
    given: dict, work: str, url: str | None, text_sha256: str | None = None, jurisdiction: str | None = None
) -> dict:
    """An event as the editor gave it, in operations.events' shape less its id and review. The affected
    work defaults to this work. The asserting work defaults to this work too, unless the change names an
    amending law only by its citation (one the workbench does not hold): then it is none, never this law,
    which would say the law amends itself (correctness review, 2026-12-06). The evidence's address
    defaults to the document's source only for what this law itself asserts. ``text_sha256``: the text of
    the affected law the editor is looking at, which "in this text?" is answered for. A change to a law the
    workbench does not hold names it as cited, and has no affected work (workbench.law_links)."""
    if not isinstance(given, dict):
        raise ValueError("the event must be an object")
    evidence = given.get("evidence") or {}
    locators = given.get("locators") or []
    if not isinstance(evidence, dict) or not isinstance(locators, list):
        raise ValueError("evidence must be an object and locators a list")
    date_from = _clean(given.get("date_from"))
    change = change_fields(given.get("change"), text_sha256)
    cited = (change or {}).get("asserting_citation")
    asserting = _clean(given.get("asserting_work")) if "asserting_work" in given else None
    if asserting is None and not cited:
        asserting = work
    if asserting == work and cited and "asserting_work" not in given:
        asserting = None
    named = (change or {}).get("affected_citation")
    affected = _clean(given.get("affected_work", None if named else work))
    if named:
        change["affected_key"] = law_links.key_of(jurisdiction, named)
    return {
        "type": given.get("type"),
        "affected_work": affected,
        "asserting_work": asserting,
        "scope": given.get("scope") or "whole",
        "locators": [x for x in (_clean(v) for v in locators) if x],
        "date_from": date_from,
        "date_to": _clean(given.get("date_to")),
        "precision": given.get("precision") or ("day" if date_from else "unknown"),
        "conditions": _clean(given.get("conditions")),
        "evidence": {
            "url": _clean(evidence.get("url")) or (url if asserting == work else None),
            "locator": _clean(evidence.get("locator")),
            "quote": _clean(evidence.get("quote")),
        },
        "supersedes": _clean(given.get("supersedes")),
        **({"change": change} if change else {}),
    }


def change_fields(given, text_sha256: str | None = None) -> dict | None:
    """The change an event makes to the words of its law, as the editor gave it, or None. Unknown keys
    are dropped; lengths are capped where the screen caps them.

    "In this text?" is answered for one text of the affected law: ``text_sha256``, the text the server
    built for the document it was saved on (never a hash the client sends). Answers are kept per text
    (``in_texts``), since each language version and each later text of a law is its own text; a text
    without an answer is "not checked" (correctness review, 2026-12-06)."""
    if not given:
        return None
    if not isinstance(given, dict):
        raise ValueError("the change must be an object")
    inserted = given.get("inserted") or []
    if not isinstance(inserted, list):
        raise ValueError("inserted provisions must be a list")
    out = {
        "effect": _clean(given.get("effect")),
        "asserting_citation": (_clean(given.get("asserting_citation")) or "")[:300] or None,
        "asserting_provision": (_clean(given.get("asserting_provision")) or "")[:80] or None,
        "inserted": [x[:40] for x in (_clean(v) for v in inserted) if x][:50],
        "insert_after": _clean(given.get("insert_after")),
        "in_this_text": _clean(given.get("in_this_text")) or "unknown",
        "note": (_clean(given.get("note")) or "")[:1000] or None,
        "amending_words": _words(given.get("amending_words")),
        # The law changed, and the part of it changed, as cited: where the workbench does not hold the law,
        # or its text does not hold the part because an earlier change inserted it.
        "affected_citation": (_clean(given.get("affected_citation")) or "")[:300] or None,
        "affected_provision": (_clean(given.get("affected_provision")) or "")[:80] or None,
        "put_in_by": _put_in_by(given.get("put_in_by")),
    }
    if out["effect"] is not None and out["effect"] not in TEXTUAL_EFFECTS:
        raise ValueError(f"the change's effect must be one of {', '.join(TEXTUAL_EFFECTS)}")
    if out["in_this_text"] not in IN_THIS_TEXT:
        raise ValueError(f"in this text must be one of {', '.join(IN_THIS_TEXT)}")
    if out["effect"] == "inserted" and not out["inserted"]:
        raise ValueError("an insertion names the provisions it inserts (s. 41A)")
    if out["inserted"] and out["effect"] != "inserted":
        raise ValueError("only an insertion names new provisions")
    if out["effect"] == "inserted" and not (out["insert_after"] or out["affected_provision"]):
        raise ValueError("an insertion says which provision it follows")
    answer = out.pop("in_this_text")
    explicit = "in_this_text" in given  # left out: the answers already given stand
    if text_sha256 and not SHA256.fullmatch(text_sha256):
        raise ValueError("the text's hash is not a SHA-256")
    kept = {k: v for k, v in out.items() if v not in (None, [], "")}
    if not kept and answer == "unknown":
        return None
    return {**kept, "in_texts": {text_sha256: answer} if text_sha256 and explicit else {}}


def _put_in_by(given) -> dict | None:
    """The earlier Act, and its provision, that put the changed words into the law: one step back only."""
    if not given:
        return None
    if not isinstance(given, dict):
        raise ValueError("the earlier Act that put the words in must be an object")
    out = {k: _clean(given.get(k)) for k in ("work", "locator", "provision")}
    if not out["work"] or not out["locator"]:
        raise ValueError("name the earlier Act and its section that put those words in")
    if len(out["work"]) > 160 or len(out["locator"]) > 200:
        raise ValueError("the earlier Act's record id or section is too long")
    return {**out, "provision": (out["provision"] or out["locator"])[:80]}


def taken_answer(fields: dict, text_sha256: str | None) -> str | None:
    """The "in this text?" answer given for ``text_sha256``, taken out of the event's fields: it is kept
    beside the event, for the document saved on (workbench.inclusion), never in the event. None when none
    was given: the answers already recorded stand. "unknown" resets this document's answer only."""
    change = fields.get("change")
    if not change:
        return None
    answers = change.pop("in_texts", None) or {}
    if not change:
        del fields["change"]
    return answers.get(text_sha256) if text_sha256 else None


def bare(event: dict) -> dict:
    """An event as it stands without any "in this text?" answer, legacy ones included."""
    out = dict(event)
    change = {k: v for k, v in (out.get("change") or {}).items() if k != "in_texts"}
    out.pop("change", None)
    if change:
        out["change"] = change
    return out


def legacy_answer(revisions: list[dict], text_sha256: str) -> str | None:
    """The answer an event's revisions kept for these words before answers were kept per edition: shown to
    reviewers as a hint only, never published (S1 Q04.2 migration: a hash does not name the edition)."""
    for row in revisions:  # newest first
        found = ((row["event"].get("change") or {}).get("in_texts") or {}).get(text_sha256)
        if found:
            return found
    return None


def as_published(fields: dict) -> dict:
    """The event as operations.events reads it: without the workbench's "change"."""
    return {k: v for k, v in fields.items() if k != "change"}


def check_event(event_id: str, fields: dict, *, complete: bool, work: str, provisions: set[str]) -> EventIn:
    """The event as publishing will read it (raises ValueError). A proposal may still lack its affected
    work and its evidence's address; a reviewed event may not. Provisions named in this work must be in
    its text as it now stands; another work's are checked when the events are published."""
    probe = {**as_published(fields), "id": event_id, "reviewed_by": "-", "reviewed_at": datetime.now(UTC)}
    change = fields.get("change") or {}
    inserting = change.get("effect") == "inserted"
    as_cited = change.get("affected_provision")
    if fields["affected_work"] is None and change.get("affected_citation"):
        if not change.get("effect"):
            raise ValueError("say what the later law does to the law it changes")
        if fields["locators"] or change.get("insert_after"):
            raise ValueError("the workbench does not hold that law: give its section as cited (s. 39A(2))")
        if not as_cited and fields["scope"] != "whole":
            raise ValueError("name the section changed as cited (s. 39A(2)), or say it is the whole law")
        probe["affected_work"] = "-"
    if as_cited:
        # Its place is not in the text read here: checked as if it were, and never published as a legal
        # event (operations.legal_changes).
        if fields["locators"] or change.get("insert_after"):
            raise ValueError("give the section in the text, or as cited, not both")
        probe |= {"scope": "explicit_nodes", "locators": ["-"]}
    elif inserting:
        # An insertion's new provision is not in the text: its event names no provision of the text (its
        # neighbour is not what changed); it is checked here as if it named its place.
        if fields["locators"]:
            raise ValueError("an insertion names its new provisions and the one it follows, not changed ones")
        probe = {**probe, "scope": "explicit_nodes", "locators": [fields["change"]["insert_after"]]}
    if not complete:
        probe["affected_work"] = probe["affected_work"] or "-"
        probe["evidence"] = {**probe["evidence"], "url": probe["evidence"]["url"] or PLACEHOLDER_URL}
    event = EventIn.model_validate(probe)
    unknown = [x for x in fields["locators"] if fields["affected_work"] == work and x not in provisions]
    put_in = change.get("put_in_by")
    if put_in:
        if not change.get("effect"):
            raise ValueError("only a change to a law's words has an earlier Act that put them in")
        if put_in["work"] == fields["affected_work"]:
            raise ValueError("the earlier Act that put the words in is not the law changed")
        if put_in["work"] == fields["asserting_work"]:
            raise ValueError("the earlier Act that put the words in is not the Act that changes them")
        if put_in["work"] == work and put_in["locator"] not in provisions:
            unknown.append(put_in["locator"])
    after = change.get("insert_after")
    if after and fields["affected_work"] == work and after not in provisions:
        unknown.append(after)
    if change.get("effect") and fields["type"] != EFFECT_TYPE.get(change["effect"], "amended"):
        raise ValueError(
            f"a change that is {change['effect'].replace('_', ' ')} is a "
            f"{EFFECT_TYPE.get(change['effect'], 'amended')} event"
        )
    anchor = fields["evidence"]["locator"]
    if anchor and fields["asserting_work"] == work and anchor not in provisions:
        unknown.append(anchor)
    if unknown:
        raise ValueError(f"No provision {', '.join(unknown)} in this work's text")
    return event


def event_file(items: dict[str, list[dict]], names: dict[str, str]) -> EventFile:
    """The reviewed events as ``python -m operations.events publish`` reads them, each reviewed by the
    approver who marked it so (by name), at that time."""
    events = [
        {
            **as_published(head["event"]),
            "id": event_id,
            "review_state": "reviewed",
            "reviewed_by": names.get(head["author"]) or head["author"],
            "reviewed_at": head["created_at"].isoformat(),
        }
        for event_id, (head, *_) in items.items()
        if head["status"] == "reviewed"
        and head["event"].get("affected_work")
        and (head["event"].get("change") or {}).get("effect") != "inserted"
        and not (head["event"].get("change") or {}).get("affected_provision")
    ]
    return EventFile.model_validate({"events": events})


def proposed(text: publication.Text, work: str, url: str | None, held: set[str]) -> list[dict]:
    """New proposals from the text: each event's fields, what it was proposed from (its type, provision
    and the title of the law it names) and a note, less those already recorded, even if rejected."""
    out = []
    for found in propose_from(text.serialized.text.encode(), text.structure.canonical(), work, url or ""):
        title = found.get("affected_title") or ""
        key = f"{found['type']}:{found['evidence']['locator']}:{title}"[:400]
        if key in held:
            continue
        held.add(key)
        note = f"Proposed from the text{f': it repeals “{title}”' if title else ''}"
        out.append({"key": key, "fields": event_fields(found, work, url), "comment": note})
    return out


# --- amendment instructions (CPR-03) -----------------------------------------------------------------


def instruction_of(instruction_id: str, given: dict, work: str) -> Instruction:
    """The instruction as workbench.consolidation applies it (raises ValueError), amending from this
    work. Fields left empty are left out."""
    if not isinstance(given, dict) or not isinstance(given.get("amending") or {}, dict):
        raise ValueError("the instruction and its amending provision must be objects")
    amending = given.get("amending") or {}
    values = {k: v for k, v in given.items() if k not in ("id", "amending") and v not in (None, "", [])}
    by = {
        "work": work,
        "locator": _clean(amending.get("locator")) or "",
        "citation": _clean(amending.get("citation")) or "",
    }
    return Instruction.model_validate({**values, "id": instruction_id, "amending": by})


def second_review_refused(
    head: dict | None, who: str, target: str, instruction: dict
) -> tuple[int, str] | None:
    """Why a second review cannot be recorded (a status code and the reason), or None. It confirms,
    unchanged, an instruction that another editor reviewed (EDT-04)."""
    if not head or head["status"] != "reviewed":
        return 409, "Only an instruction an editor has reviewed can have its second review"
    if head["author"] == who:
        return 403, "The second review must be by an editor other than the one who reviewed it"
    if head["instruction"] != instruction or head["target_work"] != target:
        return 409, (
            "A second review confirms the instruction exactly as reviewed: to change it, save it as "
            "reviewed and ask another editor for the second review"
        )
    return None


def instructions_for(target: str, items: dict[str, list[dict]]) -> dict:
    """The second-reviewed instructions amending ``target``, from any amending work, in the order the
    applier takes them, as ``python -m workbench.consolidation build`` reads them."""
    found = [
        Instruction.model_validate({**head["instruction"], "id": instruction_id})
        for instruction_id, (head, *_) in items.items()
        if head["status"] == "second_reviewed" and head["target_work"] == target
    ]
    found.sort(key=lambda i: (i.effective_date, i.id))
    return {"instructions": [i.model_dump(mode="json", exclude_none=True) for i in found]}


# --- routes ------------------------------------------------------------------------------------------


def _shown(revisions: list[dict], key: str, value: str) -> dict:
    head = revisions[0]
    return {
        key: head[key],
        "revision": head["revision"],
        "status": head["status"],
        value: head[value],
        "comment": head["comment"],
        "author": head["author"],
        "at": head["created_at"].isoformat(),
        "document": head["act_id"],
        "history": [
            {"revision": r["revision"], "status": r["status"], "author": r["author"],
             "at": r["created_at"].isoformat(), "comment": r["comment"]}
            for r in revisions
        ],
    }  # fmt: skip


def text_for(store, library, act: dict) -> publication.Text:
    """The work's text as it now stands: what proposals are read from and provisions picked in."""
    return publication.build(
        publication.as_confirmed(act, store),
        content.final_pages(library.reading(act["id"]), store.latest_pages(act["id"])),
    )


def provisions_of(text: publication.Text) -> list[dict]:
    return [
        {
            "locator": n.locator,
            "kind": n.kind,
            "label": n.label,
            "heading": n.heading,
            "page": n.page_start,
        }
        for n in text.structure.nodes
        if n.kind not in NOT_PROVISIONS
    ]


def install(app: FastAPI, store, library, review) -> None:
    """The legal events and amendment instructions of a document's work, beside its pages and details."""

    def document(act_id: str) -> dict:
        try:
            return library.act(act_id)
        except KeyError as error:
            raise HTTPException(404, "No such document") from error

    def claimed(
        request: Request, act: dict, act_id: str, who: dict, *, approver_action: bool = False
    ) -> None:
        """One agent per work at a time, as for the rest of its review: an agent needs the work's claim to
        propose or record its events and changes; a person takes it implicitly. Events and changes are not
        part of the approval, so an approved document does not refuse them (as for a status). An approver's
        review or rejection of a proposal needs no claim: it is made in the approval pass."""
        with store.engine.begin() as db:
            claims.guard(db, act, who, token=request.headers.get("X-Claim-Token"), write=True,
                         act_id=act_id, approved_act_ids=[], approver_action=approver_action)  # fmt: skip

    def text_of(act: dict) -> publication.Text:
        return text_for(store, library, act)

    provisions = provisions_of

    def source_url(act: dict) -> str | None:
        if library.manifest_for(act["id"]).get("retrieval_mirror"):
            record = store.latest_details(review.details_key(act))
            values = (record or {}).get("details") or {}
            if values and not record_view.is_view(values):
                values = record_view.from_legacy(values, (record or {}).get("absent") or {})[0]
            confirmed = (values.get("publication.url") or "").strip()
            if confirmed:
                return confirmed
        return library.provenance(act["id"]).get("url") or act.get("url") or None

    def held(work: str) -> str | None:
        """The workbench's document for a work, if it holds one (any language version)."""
        return next((d for d in (work, f"{work}-en", f"{work}-fr", f"{work}-rw") if library.has(d)), None)

    def amended_laws(act: dict, work: str) -> list[dict]:
        """The laws this one amends, as its Details and its text name them: what a change to words it put
        in may be made to. ``held``: the workbench's document for the law, if it has one."""
        values = (store.latest_details(work) or {}).get("details") or {}
        if values and not record_view.is_view(values):
            values = record_view.from_legacy(values, {})[0]
        out, seen = [], set()
        for link in [*(values.get("relations") or []), *(act.get("relations") or [])]:
            name = _clean(link.get("target"))
            if link.get("kind") != "amends" or not name or law_links.plain(name) in seen:
                continue
            seen.add(law_links.plain(name))
            other = held(link["target_id"]) if link.get("target_id") else None
            out.append({"name": name, "work": review.details_key(document(other)) if other else None,
                        "held": other})  # fmt: skip
        return out

    def check_chain(fields: dict, work: str, beside: list[dict] = ()) -> None:
        """A change to a part its law's text does not hold is accepted only where an earlier change recorded
        here inserted the part, or the change names the Act that put it in. The earlier Act named is one the
        workbench holds, and the section named is in its text."""
        change = fields.get("change") or {}
        put_in = change.get("put_in_by")
        if put_in and put_in["work"] != work:
            other = held(put_in["work"])
            if not other:
                raise ValueError(
                    f"The workbench does not hold {put_in['work']}, named as putting the words in"
                )
            if put_in["locator"] not in {p["locator"] for p in provisions(text_of(document(other)))}:
                raise ValueError(f"No provision {put_in['locator']} in {put_in['work']}'s text")
        where, affected = change.get("affected_provision"), fields["affected_work"]
        if not where or not affected or put_in:
            return
        known = law_links.heads(store.law_link_revisions())
        rows = store.legal_events_concerning(affected, law_links.matched_events(affected, known))
        events = [
            law_links.resolved(i, head["event"], known)
            for i, (head, *_) in histories(rows, "event_id").items()
            if head["status"] != "rejected"
        ]
        for event in [*events, *beside]:
            names = (event.get("change") or {}).get("inserted") or []
            if event.get("affected_work") == affected and any(law_links.covers(n, where) for n in names):
                return
        raise ValueError(
            f"{where} is not in the law's text, and no recorded change inserted it: record that change first, "
            "or name the Act that put it in"
        )

    def attachment(name: str) -> dict:
        return {"Content-Disposition": f'attachment; filename="{name}"'}

    # --- legal events ---------------------------------------------------------------------------------

    @app.get("/api/documents/{act_id}/events")
    def legal_events(request: Request, act_id: str):
        auth.current(request, store)
        act = document(act_id)
        work = review.details_key(act)
        known = law_links.heads(store.law_link_revisions())
        items = histories(
            store.legal_events_concerning(work, law_links.matched_events(work, known)), "event_id"
        )
        text = text_of(act)
        decided = inclusion.latest(store.inclusion_decisions(items.keys()))

        def listed(revisions: list[dict]) -> dict:
            """An event as the editor shows it on this document: with this document's own answer only."""
            out = _shown(revisions, "event_id", "event")
            head = {**revisions[0]}
            head["event"] = law_links.resolved(head["event_id"], head["event"], known)
            out["matched"] = head["event"] is not revisions[0]["event"]
            decision = decided.get((head["event_id"], act["id"]))
            answer = inclusion.shown(decision, head["event"], text.text_sha256)
            event = bare(head["event"])
            if "change" in event or answer != "unknown":
                event["change"] = {**event.get("change", {}),
                                   "in_texts": {text.text_sha256: answer} if answer != "unknown" else {}}  # fmt: skip
            holds = inclusion.holds(decision, head["event"], text.text_sha256)
            out["event"] = event
            out["inclusion"] = {
                "answer": answer,
                "status": decision["status"] if holds and decision["origin"] == "direct" else None,
                "revision": decision["revision"] if decision else 0,
                # A copy made from another version, or an answer the event or the words have moved past:
                # a hint to answer again on this document, never an answer.
                "suggested": decision["answer"]
                if decision
                and (not holds or decision["origin"] != "direct")
                and decision["answer"] != "unknown"
                else None,
                "stale": bool(decision) and not holds,
                "legacy": legacy_answer(revisions, text.text_sha256),
            }
            return out

        return {
            "work": work,
            "source_url": source_url(act),
            "types": list(get_args(EVENT_TYPES)),
            "precisions": list(PRECISIONS),
            "effects": list(TEXTUAL_EFFECTS),
            "in_this_text": list(IN_THIS_TEXT),
            "text_sha256": text.text_sha256,  # the text "in this text?" was answered against
            "text_language": act.get("language"),
            # The law's other language versions the workbench holds: a batch may answer for them too.
            "other_versions": [
                other
                for other in (act.get("versions") or {}).values()
                if other != act["id"] and library.has(other)
            ],
            "provisions": provisions(text),
            "amends": amended_laws(act, work),
            "events": [
                {**listed(revisions), "recorded_on": revisions[0]["work"]} for revisions in items.values()
            ],
            "names": store.names({r["author"] for revisions in items.values() for r in revisions}),
        }

    @app.post("/api/documents/{act_id}/events/proposals")
    def propose_events(request: Request, act_id: str):
        """Record, as proposals, the events the work's text states that are not recorded yet."""
        who = auth.current(request, store, write=True, role="reviewer")
        act = document(act_id)
        work = review.details_key(act)
        recorded = {r["proposed_from"] for r in store.legal_event_revisions(work) if r["proposed_from"]}
        claimed(request, act, act_id, who)
        added = []
        for found in proposed(text_of(act), work, source_url(act), recorded):
            event_id = f"evt_{uuid.uuid4()}"
            store.save_legal_event(
                event_id,
                0,
                who["email"],
                work=work,
                act_id=act_id,
                affected_work=found["fields"]["affected_work"],
                event=found["fields"],
                status="proposed",
                proposed_from=found["key"],
                comment=found["comment"],
            )
            added.append(event_id)
        return {"added": added}

    @app.post("/api/documents/{act_id}/events")
    def save_event(request: Request, act_id: str, body: dict = JSON_BODY):
        """A new revision of an event (a new event without an id): proposed by a reviewer, or reviewed
        or rejected by an approver."""
        status = body.get("status")
        who = auth.current(request, store, write=True, role=EVENT_STATUSES.get(status, "reviewer"))
        if status not in EVENT_STATUSES:
            raise HTTPException(422, "status must be proposed, reviewed or rejected")
        act = document(act_id)
        work = review.details_key(act)
        event_id = str(body.get("event_id") or f"evt_{uuid.uuid4()}")
        if not re.fullmatch(EVENT_ID, event_id):
            raise HTTPException(422, "event_id must be evt_ followed by a UUID")
        known = law_links.heads(store.law_link_revisions())
        head = head_of(
            store.legal_events_concerning(work, law_links.matched_events(work, known)), "event_id", event_id
        )
        # A change whose law has since been matched reads as a change to that law (workbench.law_links).
        reads = law_links.resolved(event_id, head["event"], known) if head else None
        # Agents propose (status research finds the changes); reviewing, rejecting and changing a reviewed
        # event stay with approvers (CPR-02, EDT-04; plan review 2026-12-06, D-D), who decide proposals in
        # their approval pass (owner, 2026-12-10: Review → Approval). An agent account holds only the
        # reviewer role, so approvers are never agents (owner, 2026-12-10: approve accounts stay non-agent).
        if who["operator"].get("agent") and (status != "proposed" or (head and head["status"] != "proposed")):
            raise HTTPException(403, AGENT_EVENT_REFUSED)
        deciding = status in {"reviewed", "rejected"} and "approver" in who["operator"]["roles"]
        given = body.get("event") or {}
        text = None
        answer = None
        own = False
        try:
            if status != "rejected" or not head:
                text = text_of(act)
                named = isinstance(given, dict) and (given.get("change") or {}).get("affected_citation")
                # "in this text?" is for this law's text: never asked of a law only named
                own = (given.get("affected_work") or (None if named else work)) == work
                fields = event_fields(
                    given, work, source_url(act), text.text_sha256 if own else None, act.get("jurisdiction")
                )
                answer = taken_answer(fields, text.text_sha256 if own else None)
        except ValidationError as error:
            raise HTTPException(422, problems(error)) from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        # A reviewed event is not edited: what publishing read stays as it was; a correction is a new event
        # that supersedes it, or a rejection (operations.events; correctness review, 2026-12-06). Its answer
        # for another edition is not an edit: it is kept beside the event (S1 Q04.2, AR05).
        if head and head["status"] == "reviewed" and status != "rejected":
            if bare(fields) not in (bare(head["event"]), bare(reads)):
                raise HTTPException(
                    409, "A reviewed event is not edited: record a new event that supersedes it, or reject it"
                )
            return answered(request, act, act_id, who, {**head, "event": reads}, status, answer, text, body)
        if head and reads is not head["event"] and status != "rejected" and bare(fields) == bare(reads):
            # Read on the matched law, reviewed as it was proposed: naming its law as cited.
            fields, own = head["event"], False
        # Two accounts (D-D): an event is reviewed by an account other than the one that proposed it as it
        # stands, so it is never reviewed on revision one. A proposal read from the text and not edited
        # since may be reviewed by the account that asked for the proposals.
        if status == "reviewed":
            if not head or head["status"] != "proposed":
                raise HTTPException(409, "Propose the event first: another account reviews it")
            machine = head["revision"] == 1 and head["proposed_from"]
            if head["author"] == who["email"] and not machine:
                raise HTTPException(
                    403, "An event is reviewed by an account other than the one that proposed it"
                )
        try:
            if status == "rejected" and head:
                fields = head["event"]  # a rejection keeps the event as it stood
            else:
                held_here = {p["locator"] for p in provisions(text)}
                check_event(event_id, fields, complete=status == "reviewed", work=work, provisions=held_here)
                check_chain(fields, work)
                if fields.get("supersedes"):
                    recorded = {
                        other: held["event"].get("supersedes")
                        for other, (held, *_) in histories(store.legal_event_revisions(), "event_id").items()
                        if held["status"] != "rejected"
                    }
                    if event_id in in_a_circle(recorded | {event_id: fields["supersedes"]}):
                        raise ValueError(
                            "supersedes: the event named there already replaces this one, directly or through "
                            "others. An event replaces an earlier one, never itself"
                        )
        except ValidationError as error:
            raise HTTPException(422, problems(error)) from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        claimed(request, act, act_id, who, approver_action=deciding)
        decision = None
        if status != "rejected" and text is not None and own:
            current = latest_decision(event_id, act_id)
            if status == "proposed" and answer is not None:
                decision = decision_values(event_id, act, fields, text, answer, "direct", "proposed")
            elif status == "reviewed":
                decision = reviewed_decision(current, who, fields, text, answer, event_id, act)
            if decision is not None and "inclusion_revision" in body:
                decision["expected"] = shown_revision(body)  # the answer's revision the tab showed
        try:
            revision = store.save_legal_event(
                event_id,
                int(body.get("expected_revision", -1)),
                who["email"],
                inclusion=decision,
                # An event keeps the work it was recorded on, when edited from the law it changes.
                work=head["work"] if head else work,
                act_id=act_id,  # the document this revision was saved on (D4-01), not the first one
                affected_work=fields["affected_work"],
                event=fields,
                status=status,
                proposed_from=head["proposed_from"] if head else None,
                comment=str(body.get("comment", ""))[:2000],
            )
        except Conflict as error:
            raise HTTPException(409, str(error)) from error
        return {"event_id": event_id, "revision": revision}

    def shown_revision(body: dict) -> int:
        try:
            return int(body["inclusion_revision"])
        except (TypeError, ValueError) as error:
            raise HTTPException(422, "inclusion_revision must be a whole number") from error

    def latest_decision(event_id: str, document_id: str) -> dict | None:
        return inclusion.latest(store.inclusion_decisions([event_id])).get((event_id, document_id))

    def decision_values(event_id, act, fields, text, answer, origin, status, expected=None) -> dict:
        return {
            "event_id": event_id,
            "document_id": act["id"],
            "work": fields["affected_work"],
            "language": act.get("language"),
            "text_sha256": text.text_sha256,
            "content_digest": inclusion.legal_digest(fields),
            "answer": answer,
            "origin": origin,
            "status": status,
            "expected": expected,
        }

    def reviewed_decision(current, who, fields, text, answer, event_id, act) -> dict | None:
        """What an approver's review records for the document reviewed on. An answer is reviewed by an
        account other than the one that gave it, for the words and legal content it was given for; an
        approver's own new answer is recorded as proposed, for another account to review."""
        proposed = (
            current
            and current["status"] == "proposed"
            and current["origin"] == "direct"
            and inclusion.holds(current, fields, text.text_sha256)
            and current["author"] != who["email"]
        )
        if proposed and answer in (None, current["answer"]):
            return decision_values(event_id, act, fields, text, current["answer"], "direct", "reviewed")
        if answer is not None and not (current and current["answer"] == answer
                                       and inclusion.holds(current, fields, text.text_sha256)):  # fmt: skip
            return decision_values(event_id, act, fields, text, answer, "direct", "proposed")
        return None

    def answered(request, act, act_id, who, head, status, answer, text, body) -> dict:
        """An answer for one document beside a reviewed event, which stays as it is: proposed by a
        reviewer, then reviewed by another account (an approver)."""
        # Agents never reach here: save_event refuses them anything on an event no longer proposed
        # (AGENT_EVENT_REFUSED), so a later edition's answer on a reviewed event is a person's.
        named = law_links.missing_key(head["event"])
        if named or (head["event"].get("affected_work") or head["work"]) != review.details_key(act):
            raise HTTPException(409, "In this text? is answered on a text of the law the change is made to")
        event_id, fields = head["event_id"], head["event"]
        current = latest_decision(event_id, act_id)
        if status == "proposed":
            if answer is None:
                raise HTTPException(
                    409, "A reviewed event is not edited: record a new event that supersedes it, or reject it"
                )
            values = decision_values(event_id, act, fields, text, answer, "direct", "proposed")
        else:
            values = reviewed_decision(current, who, fields, text, answer, event_id, act)
            if values is None or values["status"] != "reviewed":
                raise HTTPException(
                    409, "Review an answer another account gave for this text, as it was given"
                )
        if "inclusion_revision" in body:
            values["expected"] = shown_revision(body)
        claimed(request, act, act_id, who, approver_action=status == "reviewed")
        try:
            saved = store.save_inclusion(who["email"], values)
        except Conflict as error:
            raise HTTPException(409, str(error)) from error
        return {"event_id": event_id, "revision": head["revision"], "inclusion_revision": saved}

    @app.post("/api/documents/{act_id}/changes/batch")
    def save_changes(request: Request, act_id: str, body: dict = JSON_BODY):
        """Many changes one amending law makes to this law, proposed at once (a Finance Act's dozens of
        sections): the amending law, date, evidence and "in this text?" are given once, then a row per
        change. Every row is checked before any is saved."""
        who = auth.current(request, store, write=True, role="reviewer")
        act = document(act_id)
        work = review.details_key(act)
        rows = body.get("rows")
        if not isinstance(rows, list) or not rows:
            raise HTTPException(422, "give at least one change")
        if len(rows) > MAX_BATCH:
            raise HTTPException(422, f"at most {MAX_BATCH} changes at a time")
        amending = body.get("amending") or {}
        evidence = body.get("evidence") or {}
        if not isinstance(amending, dict) or not isinstance(evidence, dict):
            raise HTTPException(422, "amending and evidence must be objects")
        if not _clean(evidence.get("url")):
            # Without it no one can check the changes against their source, and none can be reviewed.
            raise HTTPException(
                422, "Give the address of the amending law's text: each change is checked against it"
            )
        text = text_of(act)
        # The law the changes are made to: this one, unless another is named, by record or only as cited.
        target = body.get("target") or {}
        if not isinstance(target, dict):
            raise HTTPException(422, "the law changed must be an object")
        affected, affected_name = _clean(target.get("work")), _clean(target.get("citation"))
        if not affected and not affected_name:
            affected = work
        if affected_name and not affected:
            links = law_links.heads(store.law_link_revisions())
            key = law_links.root(law_links.key_of(act.get("jurisdiction"), affected_name), links)
            if live := (links.get(key) or {}).get("live"):
                raise HTTPException(422, f"{affected_name} is in the workbench now: choose {live['target']}")
        own = affected == work
        if not own and (body.get("in_this_text") or "unknown") != "unknown":
            raise HTTPException(
                422, "Whether the law's text includes these changes is asked on that law's own text"
            )
        if affected and not own:
            other = held(affected)
            if not other:
                raise HTTPException(
                    422, f"The workbench does not hold {affected}: give the law's name instead"
                )
            affected = review.details_key(document(other))
            own = affected == work
        known = {p["locator"] for p in provisions(text)}
        place_of = (
            law_links.places(provisions(text if own else text_of(document(held(affected)))))
            if affected
            else {}
        )
        url = source_url(act)
        # "In this text?" for every language version of the law at once (pilot, 2026-12-09): the answer is
        # this document's; each other version the workbench holds gets a copy to confirm on that version,
        # which is not an answer for it until someone does (S1 Q04.2, D4-01).
        copies = []
        if body.get("in_this_text_all_versions"):
            for other in (act.get("versions") or {}).values():
                if other != act["id"] and library.has(other):
                    found = document(other)
                    copies.append((found, text_of(found)))
        made, decisions = [], []
        for n, row in enumerate(rows, 1):
            if not isinstance(row, dict):
                raise HTTPException(422, f"change {n}: must be an object")
            effect = _clean(row.get("effect"))
            after = _clean(row.get("insert_after"))
            locators = [] if effect == "inserted" else (row.get("provisions") or [])
            whole = bool(row.get("whole")) and effect != "inserted"
            as_cited = None if whole else _clean(row.get("provision"))
            if as_cited and place_of.get(law_links.cited(as_cited)):  # in the law's text: by its place there
                found = place_of[law_links.cited(as_cited)]
                as_cited = None
                if effect == "inserted":
                    after = after or found
                else:
                    locators = locators or [found]
            if effect != "inserted" and not locators and not whole and not as_cited:
                raise HTTPException(
                    422, f"change {n}: name the provisions it changes, or say it is the whole law"
                )
            given = {
                "type": EFFECT_TYPE.get(effect, "amended") if effect else row.get("type"),
                "affected_work": affected,
                "asserting_work": _clean(amending.get("work")),
                "scope": "whole" if whole else "explicit_nodes",
                "locators": locators,
                "date_from": body.get("date_from"),
                "precision": body.get("precision"),
                "conditions": body.get("conditions"),
                "evidence": {
                    "url": evidence.get("url"),
                    # The amending law's provision is a locator only in a law the workbench holds;
                    # otherwise it is the change's "asserting provision" ("s. 3"), as cited.
                    "locator": (row.get("evidence_locator") or amending.get("locator"))
                    if _clean(amending.get("work"))
                    else None,
                    "quote": row.get("quote"),
                },
                "change": {
                    "effect": effect,
                    "asserting_citation": amending.get("citation"),
                    "asserting_provision": row.get("asserting_provision"),
                    "inserted": row.get("inserted") or [],
                    "insert_after": after,
                    "in_this_text": body.get("in_this_text"),
                    "note": row.get("note"),
                    "amending_words": row.get("amending_words"),
                    "affected_citation": affected_name,
                    "affected_provision": as_cited,
                    "put_in_by": row.get("put_in_by"),
                },
            }
            event_id = f"evt_{uuid.uuid4()}"
            try:
                if not given["asserting_work"] and not _clean(amending.get("citation")):
                    raise ValueError("name the amending law: its record id or its citation")
                mine = text.text_sha256 if own else None
                fields = event_fields(given, work, url, mine, act.get("jurisdiction"))
                answer = taken_answer(fields, mine)
                check_event(event_id, fields, complete=False, work=work, provisions=known)
                check_chain(fields, work, [made_fields for _, made_fields in made])
            except ValidationError as error:
                raise HTTPException(422, f"change {n}: {problems(error)}") from error
            except ValueError as error:
                raise HTTPException(422, f"change {n}: {error}") from error
            made.append((event_id, fields))
            if answer is not None:
                decisions.append(decision_values(event_id, act, fields, text, answer, "direct", "proposed"))
                if answer != "unknown":
                    decisions += [
                        decision_values(event_id, found, fields, other, answer, "batch_copy", "proposed")
                        for found, other in copies
                    ]
        comment = str(body.get("comment", ""))[:2000] or "Proposed with the other changes this law makes"
        claimed(request, act, act_id, who)
        # All or none: one transaction for every row.
        store.save_new_legal_events(
            [
                {"event_id": event_id, "work": work, "act_id": act_id,
                 "affected_work": fields["affected_work"], "event": fields,
                 "status": "proposed", "proposed_from": None, "comment": comment}
                for event_id, fields in made
            ],
            who["email"],
            decisions,
        )  # fmt: skip
        return {"added": [event_id for event_id, _ in made]}

    @app.get("/api/documents/{act_id}/events/export")
    def export_events(request: Request, act_id: str):
        """The work's reviewed events, as an events file to publish."""
        auth.current(request, store)
        work = review.details_key(document(act_id))
        items = histories(store.legal_event_revisions(work), "event_id")
        names = store.names({revisions[0]["author"] for revisions in items.values()})
        try:
            found = event_file(items, names)
        except ValidationError as error:
            raise HTTPException(409, f"The reviewed events do not validate: {problems(error)}") from error
        return JSONResponse(
            found.model_dump(mode="json", exclude_none=True), headers=attachment(f"{work}.events.json")
        )

    # --- amendment instructions ---------------------------------------------------------------------

    @app.get("/api/documents/{act_id}/instructions")
    def amendment_instructions(request: Request, act_id: str):
        auth.current(request, store)
        act = document(act_id)
        work = review.details_key(act)
        items = histories(store.instruction_revisions(work), "instruction_id")
        shown = [
            {**_shown(revisions, "instruction_id", "instruction"), "target_work": revisions[0]["target_work"]}
            for revisions in items.values()
        ]
        return {
            "work": work,
            "operations": list(OPERATIONS),
            "provisions": provisions(text_of(act)),
            "instructions": shown,
            "targets": {i["target_work"]: held(i["target_work"]) for i in shown},
            "names": store.names({r["author"] for revisions in items.values() for r in revisions}),
        }

    @app.post("/api/documents/{act_id}/instructions")
    def save_instruction(request: Request, act_id: str, body: dict = JSON_BODY):
        """A new revision of an instruction: proposed or reviewed by an editor; second-reviewed by an
        approver other than the editor who reviewed it, confirming it unchanged; or rejected."""
        status = body.get("status")
        who = auth.current(request, store, write=True, role=INSTRUCTION_STATUSES.get(status, "reviewer"))
        if who["operator"].get("agent"):
            raise HTTPException(403, AGENT_WRITE_REFUSED)
        if status not in INSTRUCTION_STATUSES:
            raise HTTPException(422, f"status must be one of {', '.join(INSTRUCTION_STATUSES)}")
        act = document(act_id)
        work = review.details_key(act)
        instruction_id = str(body.get("instruction_id") or f"ins_{uuid.uuid4().hex[:16]}")
        if not INSTRUCTION_ID.fullmatch(instruction_id):
            raise HTTPException(422, "instruction_id must be up to 80 letters, digits and _ . : -")
        head = head_of(store.instruction_revisions(work), "instruction_id", instruction_id)
        target = _clean(body.get("target_work")) or ""
        if status == "rejected" and head:
            instruction, target = head["instruction"], head["target_work"]  # kept as it was
        else:
            if not 1 <= len(target) <= 160:
                raise HTTPException(422, "Name the work this instruction amends")
            try:
                parsed = instruction_of(instruction_id, body.get("instruction") or {}, work)
            except ValidationError as error:
                raise HTTPException(422, problems(error)) from error
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
            if parsed.amending.locator not in {p["locator"] for p in provisions(text_of(act))}:
                raise HTTPException(422, "Choose the amending provision from this work's text")
            if not parsed.amending.citation:
                raise HTTPException(422, "Cite the amending provision")
            instruction = parsed.model_dump(mode="json", exclude={"id"})
        refused = status == "second_reviewed" and second_review_refused(
            head, who["email"], target, instruction
        )
        if refused:
            raise HTTPException(*refused)
        try:
            revision = store.save_instruction(
                instruction_id,
                int(body.get("expected_revision", -1)),
                who["email"],
                work=work,
                act_id=act_id,
                target_work=target,
                instruction=instruction,
                status=status,
                comment=str(body.get("comment", ""))[:2000],
            )
        except Conflict as error:
            raise HTTPException(409, str(error)) from error
        return {"instruction_id": instruction_id, "revision": revision}

    @app.get("/api/instructions/export")
    def export_instructions(request: Request, target: str = ""):
        """The second-reviewed instructions amending one work, from every amending work."""
        auth.current(request, store)
        target = _clean(target) or ""
        if not target:
            raise HTTPException(422, "Name the amended work: ?target=<work>")
        found = instructions_for(target, histories(store.instruction_revisions(), "instruction_id"))
        return JSONResponse(found, headers=attachment(f"{target}.instructions.json"))
