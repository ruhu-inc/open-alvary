"""One document's place on the way to readers, as five separate facts (E4, P6.2): its approval, its
public version, the last run, what is to be done next, and who does it. The document's page, the lists
and the Publishing page all show these, from this one function, so they cannot disagree.

What a run recorded says what that run left public, not what is public now. `served` asks the public
site itself; where it cannot be asked, or does not answer as expected, the public state is unconfirmed."""

import http.client
import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime
from hashlib import sha256
from urllib.parse import quote, urlencode

from api.reader import SCHEMA as READER

SITE = "ALVARY_PUBLIC_SITE_URL"  # the public website's address, where this workbench may ask it
WAIT = 5  # seconds
LARGEST = 4 * 1024 * 1024  # the site sends at most 2 MiB of a text

# What is to be done next, and by whom, for each state publishing.standing names.
NEXT = {
    "public": (None, None),
    "next_run": ("Nothing to do: the next run publishes it", "Nightly run"),
    "public_edited": ("Approve the correction", "Approver"),
    "waiting_main": ("Approve the main law first", "Approver"),
    "taken_down_next": ("Nothing to do: the next run takes it down", "Nightly run"),
    "taken_down": ("Approve it again to publish it", "Approver"),
    "text_withdrawn": ("Approve it again to publish its text", "Approver"),
}


def _at(value) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else value


def approval(head: dict | None, approved: bool, ready: bool) -> dict:
    """The candidate's own approval: what a person signed, whatever is public."""
    decision = (head or {}).get("decision")
    out = {"revision": (head or {}).get("revision"), "at": _at((head or {}).get("created_at"))}
    if approved:
        return out | {"state": "approved", "words": "Approved as it stands"}
    if decision == "approved":
        return out | {"state": "correction_waits", "words": "Correction awaiting approval"}
    if decision == "revoked":
        return out | {"state": "revoked", "words": "Approval revoked"}
    return out | {
        "state": "ready" if ready else "in_review",
        "words": "Ready for approval" if ready else "Not approved yet",
    }


def public(status: dict | None) -> dict:
    """What the last run left public, with the approval each part stands under."""
    if not status:
        return {"state": "never", "words": "Never published", "record": None, "text": None}
    details, text = status["details"] == "public", status["text"] == "public"
    if (details or text) and "publication_evidence" in status and status["publication_evidence"] is None:
        return {
            "state": "unconfirmed",
            "words": "Public state unconfirmed: published before approvals were kept with it",
            "record": None,
            "text": None,
        }
    evidence = status.get("publication_evidence") or {}
    record = (evidence.get("record") or {}).get("revision") if details else None
    texts = [p.get("revision") for p in (evidence.get("versions") or {}).values()] if text else []
    words = max((n for n in texts if n), default=None)
    if not details and not text:
        gone = status["details"] == "taken_down" or status["text"] == "withdrawn"
        said = "Unavailable: taken down" if gone else "Not public"
        return {"state": "taken_down" if gone else "none", "words": said, "record": None, "text": None}

    def under(number):
        return f" (approval {number})" if number else ""

    if text and record == words:
        said = f"Details and text{under(record)}"
    elif text:
        said = f"Details{under(record)}; text{under(words)}"
    else:
        said = f"Details only{under(record)}"
        if status["text"] == "withdrawn":
            said += ". Text unavailable"
    return {"state": "public", "words": said, "record": record, "text": words}


def facts(
    state: str | None,
    *,
    head: dict | None,
    approved: bool,
    status: dict | None,
    ready: bool,
    problem: str | None = None,
    undecided: bool = False,
) -> dict:
    """`state` is the word publishing.standing (or publishing.short) has for the document; `problem` is what
    of its Details stops publication, and `undecided` whether its country has no standing decision."""
    out = {
        "approval": approval(head, approved, ready),
        "public": public(status),
        "last_run": {
            "run": status.get("run_id"),
            "at": _at(status.get("updated_at")),
            "words": status.get("reason") or "",
        }
        if status
        else None,
    }
    if state == "blocked":
        if undecided:
            action, role = "Decide on publishing for this country", "Owner"
        elif problem:
            action, role = problem, "Reviewer"
        else:
            action, role = "Correct what the last run reported, then approve again", "Reviewer"
    elif state == "evidence_waits":
        action, role = (
            ("Nothing to do: the next run checks the approval", "Nightly run")
            if approved
            else ("Compare the public versions with the source", "Approver")
        )
    elif state in NEXT:
        action, role = NEXT[state]
    elif ready:
        action, role = "Approve it", "Approver"
    else:
        action, role = "Finish the review", "Reviewer"
    if state == "public_edited" and not ready:
        action, role = "Finish the correction", "Reviewer"
    if ready and problem and role == "Approver":  # it can be approved, and the run would then skip it
        action, role = f"{problem} Until then it can be approved but not published", "Reviewer"
    return out | {"next": {"words": action, "role": role} if action else None}


def asked() -> bool:
    """Whether this workbench is set up to ask the public site."""
    return bool(os.environ.get(SITE))


def address(work: str, anchor: str | None = None, text: dict | None = None) -> str | None:
    """The record's page on the public site, at one of its parts: of the very text named, for the page opens
    another language otherwise (V15)."""
    site = os.environ.get(SITE, "").rstrip("/")
    if not site:
        return None
    named = {"lang": (text or {}).get("language"), "version": (text or {}).get("id")}
    query = urlencode({name: value for name, value in named.items() if value})
    at = f"#{quote(anchor)}" if anchor else ""
    return f"{site}/sources/{quote(work, safe='')}{f'?{query}' if query else ''}{at}"


class _Here(urllib.request.HTTPRedirectHandler):
    """No redirect is followed: another address's answer is not the public site's."""

    def redirect_request(self, *_args, **_kwargs):
        return None


def _get(url: str) -> tuple[int, dict]:
    request = urllib.request.Request(url, headers={"User-Agent": "open-alvary-workbench"})
    try:
        with urllib.request.build_opener(_Here).open(request, timeout=WAIT) as answer:
            found = json.loads(answer.read(LARGEST))
    except urllib.error.HTTPError as refused:
        return refused.code, {}
    except http.client.HTTPException as broken:  # cut short, or not HTTP: no answer, never an error here
        raise OSError(str(broken)) from broken
    if not isinstance(found, dict):
        raise ValueError("not a record")
    return answer.status, found


def _a_text(answer: dict) -> bool:
    """Whether an answer has the shape of a text the site sends: anything else is no answer, never an error
    here (F13, V17). It has words, and they are the ones whose hash it gives (V16); and it is one the record page
    shows: of the page's own contract, in a language, and in the list of the record's texts (D10)."""
    text, nodes, words = answer.get("text"), answer.get("nodes"), answer.get("canonical_text")
    texts = answer.get("texts")
    return (
        answer.get("schema") == READER
        and isinstance(text, dict)
        and isinstance(text.get("language"), str)
        and bool(text["language"].strip())
        and isinstance(texts, list)
        and all(isinstance(one, dict) and isinstance(one.get("id"), str) for one in texts)
        and text.get("id") in [one["id"] for one in texts]
        and isinstance(words, str)
        and bool(words.strip())
        and sha256(words.encode()).hexdigest() == text.get("content_hash")
        and isinstance(nodes, list)
        and all(
            isinstance(node, dict)
            and isinstance(node.get("locator") or "", str)
            and isinstance(node.get("kind") or "", str)
            for node in nodes
        )
    )


def served(
    work: str,
    status: dict | None,
    texts: dict[int, str],
    get: Callable[[str], tuple[int, dict]] | None = None,
    sent: list | None = None,
) -> dict:
    """What readers are sent at this moment, asked of the public site. `texts` is the text hash of each
    approval of the document. Anything but a plain answer is "unconfirmed", never "public". ``sent`` is
    given each text the site answered with, once it is known to be an approved one, with the approval it is
    of (``approval``)."""
    get = get or _get
    site = os.environ.get(SITE, "").rstrip("/")
    unconfirmed = {"state": "unconfirmed", "words": "Public state unconfirmed"}
    if not site:
        return unconfirmed | {"why": "This workbench is not set up to ask the public site."}
    evidence = (status or {}).get("publication_evidence") or {}
    versions = (evidence.get("versions") or {}) if (status or {}).get("text") == "public" else {}
    address = f"{site}/site/v1/sources/{quote(work, safe='')}"
    try:
        if not versions:
            code, answer = get(address)
            if code == 200 and answer.get("id") != work:  # a page of the site, or another record (KT-AP-02)
                return unconfirmed | {"why": "The public site's answer does not name this record."}
            if code == 200:
                return {"state": "details", "words": "Readers see the details. There is no text to check."}
            if code in (404, 410):
                return {"state": "gone", "words": "Readers see nothing of it"}
            return unconfirmed | {"why": f"The public site answered {code}."}
        found = []
        for version, proof in sorted(versions.items()):
            code, answer = get(f"{address}/text?version={quote(version, safe='')}")
            if code in (404, 410):
                return {"state": "gone", "words": "Text unavailable to readers"}
            if code != 200:
                return unconfirmed | {"why": f"The public site answered {code}."}
            if not _a_text(answer):
                return unconfirmed | {"why": "The public site's answer is not a text."}
            text = answer["text"]
            expected = texts.get(proof.get("revision"))
            if text.get("id") != version or not expected or text.get("content_hash") != expected:
                return unconfirmed | {"why": "The public site sent a text other than the one approved."}
            found.append(proof["revision"])
            if sent is not None:
                sent.append(answer | {"approval": proof["revision"]})
    except (OSError, ValueError):
        return unconfirmed | {"why": "The public site did not answer."}
    return {"state": "served", "words": f"Readers are sent approval {max(found)}", "revision": max(found)}
