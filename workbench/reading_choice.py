"""The private comparison signed for competing files of one work.

Approval IDs give a database order under the work lock, including exact time ties.
Only a new substantive reading or an explicit choice moves that reading forward.
A rank is never evidence of permission to publish.
"""

import hashlib
import json
import os


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def enabled(work):
    return work in {
        s.strip() for s in os.environ.get("ALVARY_READING_CHOICE_WORKS", "").split(",") if s.strip()
    }


def snapshot(act, now, provenance):
    values = (now.get("component") or {}).get("values") or {}
    role = values.get("component_role") or "main"
    scope = [
        act.get("work") or act["id"],
        (act.get("language") or "").strip() or "en",
        role,
        values.get("component_key") if role != "main" else None,
    ]
    text = now["text"]
    source = [
        provenance.get("sha256"),
        provenance.get("url"),
        provenance.get("retrieved_at"),
        values.get("official_copy_url"),
    ]
    if not source[0] or not source[2]:
        raise ValueError("Missing source evidence")
    return {
        "scope": scope,
        "source": digest(source),
        "reading": digest([scope, source, text.text_sha256, text.structure_sha256, text.profile_id]),
        "wording": text.text_sha256,
        "structure": text.structure_sha256,
        "pages": [
            [p["page"], (now.get("latest", {}).get(p["page"]) or {}).get("revision", 0)]
            for p in (now.get("reading") or {}).get("pages", [])
        ],
    }


def rank(rows, reading):
    """Earliest matching approval unless the approver later chose to open it."""
    first = explicit = 0
    for row in rows:
        choice = row.get("reading_choice")
        if row["decision"] != "approved" or not choice or choice["reading"] != reading:
            continue
        sequence = row["id"]
        if type(sequence) is not int or sequence <= 0:
            raise ValueError("The approval has no decision order")
        base = choice.get("inherited_rank") or sequence
        if type(base) is not int or not 0 < base <= sequence:
            raise ValueError("Invalid inherited rank")
        first = min(first or base, base)
        if choice["open"]:
            explicit = max(explicit, sequence)
    return explicit or first


def comparison(act, now, siblings, library, state, statuses):
    """Build one frozen comparison without copying foreign words into the panel."""
    current = act["id"]
    mine = snapshot(act, now, library.provenance(current))
    decisions = list(now["approvals"])
    manifest = []
    alternatives = []
    for other in sorted(siblings, key=lambda doc: doc["id"]):
        doc = other["id"]
        if doc == current:
            continue
        if (other.get("language") or "en").strip() != mine["scope"][1]:
            continue
        if other.get("text_held"):
            manifest.append([doc, "held"])
            continue
        info = state(library.act(doc), text=True)
        decisions.extend(info["approvals"])
        head = info.get("head") or {}
        actual = snapshot(other, info, library.provenance(doc))
        manifest.append(
            [doc, head.get("id"), head.get("revision"), info["approved"], info["details_sha256"], actual]
        )
        choice = head.get("reading_choice") or {}
        if (head.get("materials") or {}).get("withheld_wording") or head.get("decision") != "approved":
            continue
        waiting = not info["approved"]
        if waiting:
            # An edited file still contributes the exact last public reading,
            # never its draft. Bind that publication to the signed comparison.
            status = statuses.get(doc) or {}
            proof = (status.get("publication_evidence") or {}).get("versions") or {}
            manifest.append([doc, status.get("text"), proof])
            if (
                status.get("text") != "public"
                or not choice
                or not any(
                    p.get("revision") == head["revision"]
                    and (p.get("preference") or {}).get("reading") == choice["reading"]
                    for p in proof.values()
                )
            ):
                continue
            actual = choice
        elif info["text"].errors or (choice and choice.get("reading") != actual["reading"]):
            continue
        if actual["scope"] != mine["scope"]:
            continue
        alternatives.append(
            {
                "document": doc,
                "waiting": waiting,
                "revision": head["revision"],
                "reading": actual["reading"],
                "different_words": actual["wording"] != mine["wording"],
                "different_structure": actual["structure"] != mine["structure"],
            }
        )
    evidence = (statuses.get(current) or {}).get("publication_evidence") or {}
    for item in alternatives:
        item["rank"] = rank(decisions, item.pop("reading"))
    prior = rank(decisions, mine["reading"])
    parents = []
    history = {row["revision"]: row for row in now["approvals"]}
    for version, proof in sorted((evidence.get("versions") or {}).items()):
        related = history.get(proof.get("revision")) or {}
        previous = related.get("reading_choice") or {}
        if (
            not prior
            and previous.get("scope") == mine["scope"]
            and previous["reading"] == (proof.get("preference") or {}).get("reading")
            and related["decision"] == "approved"
        ):
            parents.append(
                {
                    "version": version,
                    "revision": related["revision"],
                    "reading": previous["reading"],
                    "wording": previous["wording"],
                }
            )
    existing = next(
        (
            r["reading_choice"]
            for r in now["approvals"]
            if (r.get("reading_choice") or {}).get("reading") == mine["reading"]
        ),
        {},
    )
    others = sorted(alternatives, key=lambda r: (-r["rank"], r["document"]))
    predicted = current if not prior or not others or prior > others[0]["rank"] else others[0]["document"]
    return {
        "document": current,
        "snapshot": mine,
        "others": others,
        "rank": prior,
        "ordinary": predicted,
        "parents": parents,
        "existing_parent": existing.get("parent"),
        "existing_merge": existing.get("merged_from", []),
        "existing_independent": existing.get("independent", False),
        "comparison": digest([mine, manifest, prior, others, predicted, parents]),
    }


def signed(panel, body):
    explicit = body.get("open_reading", False)
    if type(explicit) is not bool:
        raise ValueError("Choose whether to open this reading.")
    reason = body.get("reading_reason", "")
    if not isinstance(reason, str) or len(reason) > 1000:
        raise ValueError("Use a reading explanation of at most 1,000 characters.")
    if explicit and (not panel["others"] or not reason.strip()):
        raise ValueError("Compare the other readings and explain the change of preference.")
    distinct = (
        any(item["different_words"] for item in panel["others"]) or bool(panel["parents"])
    ) and not panel["rank"]
    revision = body.get("revision_of")
    merged = body.get("merged_from", [])
    if (
        not isinstance(merged, list)
        or not all(isinstance(v, str) for v in merged)
        or (
            merged
            and (len(set(merged)) != len(merged) or len(merged) < 2 or revision is not None or not distinct)
        )
    ):
        raise ValueError("Choose at least two distinct published versions to replace together.")
    sources = [item for item in panel["parents"] if item["version"] in merged]
    if len(sources) != len(merged):
        raise ValueError("One of the selected predecessors is no longer available.")
    independent = body.get("independent_reading", False)
    parent = next((item for item in panel["parents"] if item["version"] == revision), None)
    if (
        type(independent) is not bool
        or (revision is not None and not parent)
        or (independent and (parent or sources or not distinct))
    ):
        raise ValueError("Choose one supported relationship for this text.")
    if distinct and (not (independent or parent or sources) or not reason.strip()):
        raise ValueError("Identify the earlier version or confirm an independent alternative with evidence.")
    return panel["snapshot"] | {
        "inherited_rank": panel["rank"],
        "comparison": panel["comparison"],
        "open": explicit,
        "independent": independent or panel["existing_independent"],
        "parent": parent or panel["existing_parent"],
        **(
            {"merged_from": sources or panel["existing_merge"]}
            if sources or panel.get("existing_merge")
            else {}
        ),
        "reason": reason.strip(),
        "proposed": panel["document"] if explicit else panel["ordinary"],
    }
