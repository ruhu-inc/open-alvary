"""Whether a reviewed document is approved, decided once for the workbench and for publishing
(operations.publish): its pages, its details (shared by a work's language versions) and whether
the latest approval still covers both exactly."""

import os
from datetime import UTC, datetime

from pydantic import ValidationError

from ingestion import cited_names
from workbench import content, details, publication, record_view, routing

# Families eligible for online legal-status research and ALVARY_REVIEW_STATUS_GATE (design §8).
STATUS_RESEARCH_FAMILIES = frozenset(
    {
        "constitution",
        "legislation",
        "subsidiary_legislation",
        "executive_instrument",
        "treaty",
        "regional_instrument",
    }
)
STATUS_RESEARCH_PENDING_MESSAGE = "Legal status: research pending."


def status_gate_enabled() -> bool:
    """Whether ALVARY_REVIEW_STATUS_GATE is switched on (off by default)."""
    return os.environ.get("ALVARY_REVIEW_STATUS_GATE", "off").strip().lower() == "on"


def research_pending(record: dict | None, act: dict | None, status_row: dict | None) -> bool:
    """status_research_pending, with the work's status record (Phase 1b) in place of the Details' status
    where it has one that is not rejected."""
    from workbench.status import pending_for

    by_record = pending_for(status_row)
    if by_record is None:
        return status_research_pending(record, act)
    if not record or record.get("status") != "confirmed":
        return False
    raw = record.get("details") or {}
    values = raw if record_view.is_view(raw) else record_view.from_legacy(raw, record.get("absent") or {})[0]
    family = values.get("identity.family") or record_view.family_for((act or {}).get("type"))
    return family in STATUS_RESEARCH_FAMILIES and by_record


def status_research_pending(record: dict | None, act: dict | None = None) -> bool:
    """Whether a work's confirmed Details are still waiting for online legal-status research.

    Pending is a state the workbench can see (design §8): the latest detail revision is confirmed,
    its identity.family is in STATUS_RESEARCH_FAMILIES, status.legal is "unknown" (or unset), and
    status.note is empty. Writing what each source answered in status.note ends the pending state.
    """
    if not record or record.get("status") != "confirmed":
        return False
    raw = record.get("details") or {}
    values = raw if record_view.is_view(raw) else record_view.from_legacy(raw, record.get("absent") or {})[0]
    family = values.get("identity.family") or record_view.family_for((act or {}).get("type"))
    if family not in STATUS_RESEARCH_FAMILIES:
        return False
    legal = values.get("status.legal") or "unknown"
    note = (values.get("status.note") or "").strip()
    return legal == "unknown" and note == ""


def to_do(readiness: dict) -> dict[int, str]:
    """What each page still needs, as a reviewer is shown it: ``review`` (the whole page against the
    image) or ``flags`` (its flags resolved); a page needing nothing is left out. Audit pages are
    reviewed blind (CPR-01): a sampled page is a ``review`` page exactly like a ``full`` one."""
    out = dict.fromkeys(readiness["unresolved_flag_pages"], "flags")
    for flag in readiness["open_high_flags"]:
        out.setdefault(flag["page"], "flags")
    out.update(dict.fromkeys([*readiness["unchecked_pages"], *readiness["stale_pages"]], "review"))
    return out


def blind(readiness: dict) -> dict:
    """Readiness as anyone reviewing pages sees it: what is left to do, never which pages are the audit
    sample or why each page was routed (the plan stays with the approval)."""
    return {key: value for key, value in readiness.items() if key != "routing"}


def covers(head: dict | None, content_sha: str, details_sha: str | None, record: dict | None) -> bool:
    """Whether an approval covers a document as it now stands: approved, with the same text and the
    same confirmed Details."""
    return bool(
        head
        and head["decision"] == "approved"
        and head["content_sha256"] == content_sha
        and head.get("details_sha256") == details_sha
        and record
        and record["status"] == "confirmed"
    )


class Review:
    def __init__(self, store, library, profiles):
        self.store, self.library, self.profiles = store, library, profiles
        self._opinion_orders: tuple[list, dict[str, int]] | None = None

    def opinion_order(self, act: dict) -> int | None:
        """An opinion's default place in its work (content.opinion_orders), read once per library."""
        documents = self.library.documents() if hasattr(self.library, "documents") else []
        if self._opinion_orders is None or self._opinion_orders[0] is not documents:
            self._opinion_orders = (documents, content.opinion_orders(documents))
        return self._opinion_orders[1].get(act["id"])

    def details_key(self, document: dict) -> str:
        """Whose details these are: the work, shared by its language versions (Rwanda's three
        texts of one law), or the document itself."""
        return document.get("work") or document["id"]

    def version_title(self, act: dict, language: str | None) -> str:
        """The title a language version of this work was prepared with ("" where it has none here)."""
        # A document that names no language and no other versions (a Nigerian Act) is its one version.
        if language and (language == act.get("language") or not (act.get("language") or act.get("versions"))):
            return self.prepared_title(act)
        other = (act.get("versions") or {}).get(language or "")
        return self.library.listed(other).get("title", "") if other and self.library.has(other) else ""

    def prepared_title(self, act: dict) -> str:
        """The title a document was prepared with; a Nigerian one as cases and laws are cited, where its
        collection holds it in the capitals it is printed in (prepared before 2026-11-16)."""
        title = act.get("title") or ""
        if not cited_names.is_cited_here(act):
            return title
        if "suggested" not in act:  # as its manifest lists it
            return cited_names.listed_title(title)
        return cited_names.title_of(title, act["suggested"])[0]

    def component_info(self, act: dict, component_record: dict | None = None) -> dict:
        """Resolved Level 2 component metadata: manifest defaults overlaid with any saved Level 2 revision."""
        defaults = content.component_defaults(act)
        if defaults["component_role"] == "opinion" and not isinstance(act.get("component_order"), int):
            defaults["component_order"] = self.opinion_order(act) or defaults["component_order"]
        saved = content.normalize_component_details(component_record)
        values = {**defaults, **{k: v for k, v in saved.items() if v is not None}}
        if values["component_role"] == "main":
            values["component_order"] = 0
        elif not isinstance(values.get("component_order"), int):
            values["component_order"] = content.parse_component_order(values.get("component_key"), 1)
        out = {
            "values": values,
            "defaults": defaults,
            "overrides": saved,
            "revision": component_record["revision"] if component_record else 0,
        }
        if component_record:
            out.update(
                author=component_record["author"],
                at=component_record["created_at"].isoformat(),
                comment=component_record.get("comment", ""),
            )
        return out

    def role_when_approved(self, act: dict, head: dict) -> str:
        """Whether a document was the main text or a component (annex, opinion) when `head` approved it,
        whatever was saved since: its component details as they then stood."""

        def aware(when) -> datetime:
            when = when if isinstance(when, datetime) else datetime.fromisoformat(str(when))
            return when if when.tzinfo else when.replace(tzinfo=UTC)

        then = aware(head["created_at"])
        saved = self.store.component_detail_history(act["id"])
        record = next((r for r in saved if aware(r["created_at"]) <= then), None)
        return self.component_info(act, record)["values"]["component_role"]

    def family_when_approved(self, act: dict, head: dict) -> str | None:
        """The family in the document's Details as they stood when `head` approved it, whatever was saved
        since; None where no Details of that time are found."""

        def aware(when) -> datetime:
            when = when if isinstance(when, datetime) else datetime.fromisoformat(str(when))
            return when if when.tzinfo else when.replace(tzinfo=UTC)

        then = aware(head["created_at"])
        saved = self.store.detail_history(self.details_key(act))
        record = next((r for r in saved if aware(r["created_at"]) <= then), None)
        if record is None:
            return None
        values = record["details"]
        if not record_view.is_view(values):  # saved under the Nigerian DETAILS-1
            values = record_view.from_legacy(values, record.get("absent") or {})[0]
        return values.get("identity.family")

    def shown_title(self, act: dict, *, record: dict | None = None, component: dict | None = None) -> str:
        """A document's title as the workbench heads and lists it: for non-main components (annexes,
        concurring opinions), its Level 2 component_title or prepared title; for main documents, its
        version's title given in the shared Work details, else the title it was prepared with."""
        comp = component or self.component_info(act, self.store.latest_component_details(act["id"]))
        if comp["values"]["component_role"] != "main":
            return (
                (comp["values"].get("component_title") or "").strip() or self.prepared_title(act) or act["id"]
            )
        if record is None:
            record = self.store.latest_details(self.details_key(act))
        rows = [
            r for r in ((record or {}).get("details") or {}).get("expressions") or [] if isinstance(r, dict)
        ]
        language = act.get("language") or (rows[0].get("language") if len(rows) == 1 else None)
        given = next(
            ((row.get("title") or "").strip() for row in rows if row.get("language") == language), ""
        )
        return given or self.prepared_title(act) or act["id"]

    def described(
        self,
        act: dict,
        record: dict | None,
        reading: dict,
        component_record: dict | None = None,
    ) -> dict:
        """The document's details in the record view: values, what is accounted for, its fields."""
        place, profile = record_view.place_for(act, self.library.manifest_for(act["id"]), self.profiles)
        if record:
            values, absent = record["details"], record["absent"]
            if not record_view.is_view(values):  # saved under the Nigerian DETAILS-1: read it in this view
                values, absent = record_view.from_legacy(values, absent)
        elif place.code == "ng" and not record_view.reader_suggested(act):
            # A first draft from the DETAILS-1 suggestions (Nigerian Acts), without the legal facts; a
            # document whose collection's reader suggested its details (a judgment) drafts from those.
            values, absent = record_view.first_draft(
                *record_view.from_legacy(
                    *details.initial(details.suggest(reading, act, self.library.manifest_for(act["id"])))
                )
            )
            if isinstance(values.get("identity.title"), str):
                values = {**values, "identity.title": cited_names.cited(values["identity.title"])[0]}
        else:  # nothing marked absent by inference: suggested beside its field (record_view.suggestions)
            values = record_view.base_values(act, self.library.manifest_for(act["id"]))
            shown = record_view.fields(values["identity.family"], values["identity.type"], profile)
            absent = record_view.first_absent(values, {spec.key for spec in shown})
        if isinstance(values.get("expressions"), list):
            # Each version's title, where none was given: the title its document was prepared with.
            values = {
                **values,
                "expressions": [
                    {**row, **({"title": title} if title else {})}
                    for row in values["expressions"]
                    for title in [row.get("title") or self.version_title(act, row.get("language"))]
                ],
            }
        if act.get("language") and isinstance(values.get("expressions"), list):
            # One record for the work; each language version is "this text" on its own page.
            values = {
                **values,
                "expressions": [
                    {**row, "this_text": "yes" if row.get("language") == act["language"] else "no"}
                    for row in values["expressions"]
                ],
            }
        family, kind = values["identity.family"], values["identity.type"]
        specs = record_view.fields(family, kind, profile)
        values, absent, left_out = record_view.for_form(values, absent, specs)
        notices = [] if record else list(record_view.usable_suggestions(act)[1])
        if note := record_view.left_out_notice(
            left_out,
            profile,
            None if record else (act.get("suggested_evidence") or {}),
            saved=bool(record),
        ):
            notices.append(note)
        return {
            "values": values,
            "absent": absent,
            "specs": specs,
            "place": place,
            "profile": profile,
            "family": family,
            "kind": kind,
            "missing": record_view.missing(values, absent, specs),
            "left_out": left_out,
            # What was put right in the reader's suggestions, and any values this form has no field for.
            "notices": notices,
        }

    def parties_named(self, act: dict) -> list[str]:
        """Every party's name the machine read or any saved revision of the Details gave, whatever they say
        now: how publishing knows a name that was taken out in order to withhold it (R01, KR-LK-01). Every
        document of the work counts, so that approving any of them confirms the same wording."""
        key = self.details_key(act)
        texts = [
            d["id"] for d in self.library.documents() if self.details_key(d) == key and not d.get("part")
        ]
        given = [
            self.described(self.library.act(i), None, self.library.reading(i), None)["values"]
            for i in texts or [act["id"]]
        ]
        given += [row["details"] or {} for row in self.store.detail_history(key)]
        rows = [row for values in given for row in values.get("profile.parties") or []]
        names = (str(row.get("name") or "").strip() for row in rows if isinstance(row, dict))
        return sorted({name for name in names if name})

    def built(self, act: dict, view: dict):
        """The validated record (document-record-1), or None while details are incomplete."""
        return self.record_and_problem(act, view)[0]

    def record_and_problem(self, act: dict, view: dict):
        """The validated record and None, or None and why the details do not make one (the publishing
        run skips a document whose record does not build, so approval waits for it: findings
        2026-11-16, item 28)."""
        try:
            return (
                record_view.to_record(
                    view["values"],
                    view["absent"],
                    view["place"],
                    view["profile"],
                    record_view.slugify(act["id"][3:]),
                ),
                None,
            )
        except ValidationError as error:
            first = error.errors()[0]
            where = ".".join(str(part) for part in first.get("loc", ()))
            return None, f"{where}: {first.get('msg', 'not valid')}" if where else first.get(
                "msg", "not valid"
            )
        except (ValueError, KeyError) as error:
            return None, str(error) or type(error).__name__

    def approved(self, document: dict) -> bool:
        """Whether the document's latest approval still covers its text and Details exactly: the
        test state() and the publisher apply, without building the text."""
        approvals = self.store.approvals(document["id"])
        head = approvals[0] if approvals else None
        if not head or head["decision"] != "approved":
            return False
        record = self.store.latest_details(self.details_key(document))
        if not record or record["status"] != "confirmed":
            return False
        details_sha = content.details_sha256(record, self.store.latest_component_details(document["id"]))
        if head.get("details_sha256") != details_sha:
            return False
        reading, latest = self.library.reading(document["id"]), self.store.latest_pages(document["id"])
        correction = self.store.structures_for([document["id"]]).get(document["id"])
        if (correction or {}).get("revision", 0) != (head.get("structure_revision") or 0):
            return False
        if correction:
            return self.state(document, text=True)["approved"]
        return covers(head, content.content_sha256(content.final_pages(reading, latest)), details_sha, record)

    def state(self, document: dict, text: bool = False, *, prefetched: dict | None = None) -> dict:
        """Everything that decides a document's review status, read once: its pages, its details,
        and whether the latest approval still covers both exactly. With text, also the canonical
        text and structure (workbench.publication), whose errors block approval; lists of many
        documents leave it out, but for one that looks ready to approve: its text is what may say it is not,
        and a list must not call ready what its own page does not."""
        reading = self.library.reading(document["id"])
        if prefetched is not None:
            latest = prefetched.get("latest", {})
            record = prefetched.get("record")
            component_record = prefetched.get("component_record")
            approvals = prefetched.get("approvals", [])
        else:
            latest = self.store.latest_pages(document["id"])
            record = self.store.latest_details(self.details_key(document))
            component_record = self.store.latest_component_details(document["id"])
            approvals = self.store.approvals(document["id"])
        final = content.final_pages(reading, latest)
        component = self.component_info(document, component_record)
        view = self.described(document, record, reading, component_record)
        sha, details_sha = content.content_sha256(final), content.details_sha256(record, component_record)
        head = approvals[0] if approvals else None
        correction = (
            prefetched["structure"]
            if prefetched is not None and "structure" in prefetched
            else self.store.structures_for([document["id"]]).get(document["id"])
        )
        approved = covers(head, sha, details_sha, record) and (
            (head or {}).get("structure_revision") or 0
        ) == (correction or {}).get("revision", 0)
        readiness = content.readiness(reading, latest, content.details_state(record, view["missing"]))
        policy = routing.load_policy()
        markers = []
        if text:
            from workbench import structure_edits, structure_inventory

            if structure_edits.enabled(document["id"]):
                markers = structure_inventory.scan(final)
        built = (
            publication.build(publication.as_confirmed(document, self.store, record=record), final, reading)
            if text
            or policy
            or correction
            or (head or {}).get("reading_choice")
            or (readiness["ready"] and not approved and not document.get("text_held"))
            else None
        )
        original = built
        if correction:
            from workbench.structure_edits import apply_saved, source_state

            built = apply_saved(
                original,
                correction,
                sha,
                details_sha,
                source_state(reading, latest, record, component_record),
            )
            if built.errors or built.structure_sha256 != (head or {}).get("structure_sha256"):
                approved = False
        if approved and (head or {}).get("reading_choice"):
            from workbench.reading_choice import snapshot

            try:
                actual = snapshot(
                    document, {"text": built, "component": component}, self.library.provenance(document["id"])
                )
                approved = actual["reading"] == head["reading_choice"]["reading"]
            except (OSError, KeyError, ValueError):
                approved = False
        if built is not None:
            readiness["text"] = {"errors": len(built.errors), "warnings": len(built.warnings)}
            readiness["ready"] = readiness["ready"] and not built.errors
            from workbench import looks

            left = [] if document.get("text_held") else looks.unanswered(built, self.store, document["id"])
            readiness["left_out"] = sorted(issue.page for issue in left)  # one for each part, by its page
        if policy is not None and built is not None:
            # CPR-01 under the owner's decision: the full pages and the audit sample must be checked, and
            # the flagged pages' flags resolved. A page someone marked as needing attention is checked
            # whole, whatever its route.
            issues: dict[int, int] = {}
            for issue in [*built.errors, *built.warnings]:
                # What review took out is asked about by itself, and is no doubt about the reading.
                if issue.page is not None and issue.code != "left_out":
                    issues[issue.page] = issues.get(issue.page, 0) + 1
            plan = routing.requirement(document["id"], reading, latest, policy, issues)
            pages = {page["page"]: page for page in reading["pages"]}
            attention = {p for p, r in latest.items() if r["status"] == "attention" and p in pages}
            unchecked = sorted(
                {p for p in plan["required_pages"] if (latest.get(p) or {}).get("status") != "checked"}
                | attention
            )
            unresolved = [
                p
                for p in plan["flag_pages"]
                if p not in attention and not routing.flags_resolved(pages[p], latest.get(p))
            ]
            readiness["routing"] = plan
            readiness["routed"] = True
            readiness["unchecked_pages"] = unchecked
            readiness["unresolved_flag_pages"] = unresolved
            readiness["ready"] = (
                not unchecked
                and not unresolved
                and not readiness["open_high_flags"]
                and not readiness["stale_pages"]
                and not readiness["missing_checks"]
                and readiness["details"]["confirmed"]
                and not built.errors
            )
        # An approval given before these words were asked about stands, here as in the lists; a new one is
        # refused until each has its reason.
        if readiness.get("left_out") and not approved:
            readiness["ready"] = False
        held = document.get("text_held")
        if held:
            # Its text cannot be published as it stands (owner, 2026-10-25): its details are reviewed and
            # approved alone, and no page waits for review.
            readiness.update(
                unchecked_pages=[],
                open_high_flags=[],
                stale_pages=[],
                unresolved_flag_pages=[],
                missing_checks=[],
                text_held=held,
                ready=readiness["details"]["confirmed"],
            )
        if record and record["status"] == "confirmed":
            # Confirmed details that still do not make a valid record are never published: say why here.
            problem = self.record_and_problem(document, view)[1]
            readiness["details"] = {**readiness["details"], "record_problem": problem}
            readiness["ready"] = readiness["ready"] and problem is None
        # The status record decides where the work has one (Phase 1b); the Details otherwise, as before.
        if prefetched is not None and "status_row" in prefetched:
            own = prefetched["status_row"]
        else:
            key = self.details_key(document)
            own = (self.store.latest_statuses([key]).get(key) or {}).get("latest")
        pending = research_pending(record, document, own)
        if pending and status_gate_enabled():
            readiness["status_pending"] = True
            readiness["status_pending_message"] = STATUS_RESEARCH_PENDING_MESSAGE
            readiness["details"] = {
                **readiness["details"],
                "status_pending": True,
                "status_pending_message": STATUS_RESEARCH_PENDING_MESSAGE,
            }
            readiness["ready"] = False
        else:
            readiness["status_pending"] = False
        return {
            "reading": reading,
            "latest": latest,
            "final": final,
            "record": record,
            "component": component,
            "component_record": component_record,
            "structure_edit": correction,
            "base_structure": original,
            "printed_markers": markers,
            "content_sha256": sha,
            "details_sha256": details_sha,
            "approvals": approvals,
            "head": head,
            "approved": approved,
            "view": view,
            "readiness": readiness,
            "text": built,
        }
