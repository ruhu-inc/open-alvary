"use strict";

// The series register and a record's publications (M11b-02, stage 2). A series is a gazette, journal or
// law report; a publication here says that a record was printed in one. Both are proposed by one account
// and decided by another, apart from the Details: saving them never takes an approved text down.
// Uses app.js's helpers (el, api, main, toast, setCrumbs, pill, message, ago, operatorName, viewData).
// No inline handlers (strict CSP).

const SERIES_KIND_LABELS = {
  gazette: "Gazette", gazette_supplement: "Gazette supplement", journal_officiel: "Journal officiel",
  law_report: "Law report", court_record: "Court record",
};
const SERIES_RELATION_LABELS = { succeeded_by: "Succeeded by", split_into: "Split into", merged_into: "Merged into" };
const SERIES_STATE = {
  proposed: ["warn", "Waiting for an approver"], checked: ["ok", "Checked"],
  rejected: ["high", "Proposal rejected"], withdrawn: ["high", "Withdrawn"],
};
const APPEARANCE_STATE = {
  waiting_check: ["warn", "Waiting for a check"], waiting_series: ["warn", "Waiting for its series"],
  series_rejected: ["high", "Its series was rejected"], details_changed: ["high", "The Details changed: propose again"],
  checked: ["ok", "Checked"], rejected: ["high", "Rejected"], withdrawn: ["high", "Withdrawn"],
};
// What the last publishing run made of a checked publication (operations.series), and what to do about it.
const PUBLISHING_OUTCOME = {
  published: ["ok", "Published"],
  waiting: ["warn", "Published as it was", "The record has an edit waiting for approval. What is public stays until then."],
  record_not_public: ["warn", "Not published", "The record is not public. The publication follows when the record is."],
  series_not_in_force: ["high", "Not published", "Its series is not in force. Have the series checked, or propose this publication again with the right series."],
  details_not_approved: ["warn", "Not published", "The Details it is read from are not approved yet. Approve the document."],
  tie_no_longer_stands: ["high", "Not published", "The approved Details no longer name this publication. Propose it again."],
  evidence_not_published: ["high", "Not published", "It is shown by a page readers cannot see: that text is not public, or was replaced. Publish the text, or propose it again with a checked address."],
  evidence_capture_missing: ["high", "Not published", "No passage was saved from the checked address. Propose it again with the passage."],
};
const ISSUE_KINDS = ["", "ordinary", "extraordinary", "special", "supplement"];

const statePill = (table, state) => pill(...(table[state] || ["low", state]));
const seriesField = (label, control, hint) => el("label", { class: "editor-field" },
  el("span", { class: "editor-label", text: label }), control, hint ? el("span", { class: "muted small", text: hint }) : null);
const textInput = (value, more = {}) => el("input", { type: "text", value: value || "", ...more });
const today = () => new Date().toISOString().slice(0, 10);

// Asks for the reason a refusal or withdrawal needs, in the page (no browser prompt): returns the form.
function reasonForm(title, action, onSend, { confidential = false } = {}) {
  const reason = el("textarea", { rows: 3, maxlength: "2000", required: true, "aria-label": "Reason" });
  const secret = confidential ? el("input", { type: "checkbox" }) : null;
  const send = el("button", { class: "danger", type: "submit", text: action });
  return el("form", { class: "series-reason", on: { submit: async (event) => {
    event.preventDefault();
    if (!reason.value.trim()) { reason.focus(); return toast("Say why"); }
    send.disabled = true;
    await onSend(reason.value.trim(), secret ? secret.checked : false);
    send.disabled = false;
  } } },
  el("p", {}, el("strong", { text: title })),
  seriesField("Reason (kept with the decision)", reason),
  secret ? el("label", { class: "role-choice" }, secret, el("span", {}, el("strong", { text: "In confidence" }), el("span", { class: "muted", text: " · the reason for the withdrawal is not disclosed to API callers" }))) : null,
  el("p", { class: "editor-actions" }, send));
}

// --- the register ------------------------------------------------------------------------------------

async function seriesListView() {
  const turn = ++app.turn;
  setCrumbs("Series");
  const [listed, unlinked] = await Promise.all([viewData("/api/series"), api("/api/series-unlinked")]);
  if (turn !== app.turn) return;
  const { series, places, may } = listed.data;
  const placeName = (code) => (places.find((p) => p.code === code) || { name: code }).name;
  const left = unlinked.ok ? unlinked.data : null;
  const used = [...new Set([...series.map((s) => s.jurisdiction), ...(left ? left.places.map((p) => p.code) : [])])].sort((a, b) => placeName(a).localeCompare(placeName(b)));
  const search = el("input", { type: "search", placeholder: "Find a series by any of its names", "aria-label": "Find a series" });
  const place = el("select", { "aria-label": "Place" }, el("option", { value: "", text: "Every place" }), used.map((code) => el("option", { value: code, text: placeName(code) })));
  const waiting = el("input", { type: "checkbox" });
  const body = el("tbody");
  const none = el("p", { class: "muted", hidden: true });
  const table = el("table", { class: "list series-list" },
    el("thead", {}, el("tr", {}, ["Series", "Place", "Kind", "State", "Records"].map((h) => el("th", { scope: "col", text: h })))),
    body);
  const draw = () => {
    const q = search.value.trim().toLowerCase();
    const shown = series.filter((s) => (!place.value || s.jurisdiction === place.value)
      && (!waiting.checked || s.state === "proposed")
      && (!q || s.series_id.includes(q) || s.names.some((n) => n.toLowerCase().includes(q))));
    body.replaceChildren(...shown.map((s) => el("tr", {},
      el("td", {}, el("a", { href: `#/series/${encodeURIComponent(s.series_id)}` }, el("strong", { text: s.name || s.series_id })),
        el("div", { class: "muted small", text: s.series_id })),
      el("td", { text: placeName(s.jurisdiction) }),
      el("td", { text: SERIES_KIND_LABELS[s.kind] || s.kind }),
      el("td", {}, statePill(SERIES_STATE, s.state), s.duplicate_of ? pill("low", "Duplicate") : null, s.lifecycle === "ended" ? pill("low", "Ended") : null),
      el("td", { text: s.appearances ? String(s.appearances) : "—" }))));
    none.hidden = shown.length > 0;
    table.hidden = !shown.length;
    none.textContent = series.length ? "No series matches. Clear the search, or propose the series if it is not here." : "No series yet. Propose the first one: the gazette or journal a law here was published in.";
  };
  for (const control of [search, place, waiting]) control.addEventListener("input", draw);
  draw();
  // The records still to link, for the place chosen above: every place first shows how many it has.
  const records = el("div", { "aria-live": "polite" });
  let asked = 0;
  const drawRecords = (found, all = false) => {
    const shown = all ? found.records : found.records.slice(0, 20);
    records.replaceChildren(
      el("p", {}, el("strong", { text: `${found.unlinked.toLocaleString()} of ${found.public.toLocaleString()}` }),
        ` public records${place.value ? ` of ${placeName(place.value)}` : ""} have no checked publication in a series.`),
      place.value || found.places.length < 2 ? "" : el("ul", { class: "series-places" }, found.places.filter((p) => p.unlinked).map((p) => el("li", {},
        el("button", { type: "button", class: "small", text: `${placeName(p.code)} · ${p.unlinked.toLocaleString()} of ${p.public.toLocaleString()}`, on: { click: () => { place.value = p.code; draw(); askRecords(); place.focus(); } } })))),
      shown.length ? el("ul", { class: "series-unlinked" }, shown.map((r) => el("li", {},
        el("a", { href: `#/doc/${encodeURIComponent(r.document_id)}/publications`, text: r.title || r.work }),
        place.value ? null : el("span", { class: "muted small", text: ` · ${placeName(r.jurisdiction)}` })))) : "",
      found.records.length > shown.length ? el("p", {}, el("button", { type: "button", class: "small", text: `Show ${found.records.length.toLocaleString()}`, on: { click: () => drawRecords(found, true) } })) : "",
      all && found.unlinked > shown.length ? el("p", { class: "muted small", text: `The first ${shown.length.toLocaleString()} are listed. Link these and the next ones appear.` }) : "");
  };
  const askRecords = async () => {
    const mine = ++asked;
    const found = await api("/api/series-unlinked" + (place.value ? `?jurisdiction=${encodeURIComponent(place.value)}` : ""));
    if (mine !== asked || turn !== app.turn) return;
    if (found.ok) drawRecords(found.data);
    else records.replaceChildren(el("p", { class: "warn", text: message(found) }));
  };
  if (left) drawRecords(left);
  place.addEventListener("change", askRecords);
  main(
    el("div", { class: "card" },
      el("h2", { text: "Series" }),
      el("p", { class: "muted", text: "The gazettes, journals and law reports that records are published in. A series is proposed by a reviewer and checked by an approver; until then nothing can be linked to it publicly." }),
      el("p", { class: "toolbar-line" }, search, place,
        el("label", { class: "role-choice" }, waiting, el("span", { text: "Waiting for an approver" })),
        may.propose ? el("a", { class: "link-button primary", href: "#/series/new", text: "Propose a series" }) : null),
      table,
      none),
    left && left.public ? el("div", { class: "card" }, el("h3", { text: "Records not yet linked" }), records) : null);
}

// The form a series is proposed or changed with. `from` is the revision it starts from, if any.
// `start`: what a new one begins with (a name and a place). `onCancel`: where it is not a page of its own.
// Each control of a row under its own visible label: a placeholder goes once something is typed.
const seriesCells = (fields) => Object.values(fields).map((control) => {
  const text = control.getAttribute("aria-label");
  control.removeAttribute("aria-label");
  return el("label", { class: `series-cell ${control.classList.contains("grow") ? "grow" : ""}` }, el("span", { class: "muted small", text }), control);
});

function seriesForm(lists, from, onSend, { start = {}, onCancel = null } = {}) {
  const { places, kinds, relations: relationKinds, series: known } = lists;
  const place = el("select", { required: true, disabled: Boolean(from) }, el("option", { value: "", text: "Choose…" }), places.map((p) => el("option", { value: p.code, text: p.name })));
  place.value = from ? from.jurisdiction : start.jurisdiction || "";
  const kind = el("select", {}, kinds.map((k) => el("option", { value: k, text: SERIES_KIND_LABELS[k] || k })));
  kind.value = from ? from.kind : "gazette";
  const languages = textInput(from ? from.languages.join(", ") : "", { placeholder: "en, or rw, en, fr", required: true });
  const publisher = textInput(from ? from.publisher : "", { maxlength: "300" });
  const lifecycle = el("select", {}, el("option", { value: "active", text: "Still published" }), el("option", { value: "ended", text: "Ended" }));
  lifecycle.value = from ? from.lifecycle : "active";
  const evidence = el("input", { type: "url", value: from ? from.evidence_url || "" : "", placeholder: "https://…" });
  const numbering = el("textarea", { rows: 2, maxlength: "2000" });
  numbering.value = from ? from.numbering_note : "";
  const reason = el("textarea", { rows: 2, maxlength: "2000" });
  const duplicate = el("select", {}, el("option", { value: "", text: "No" }), known.filter((s) => !from || s.series_id !== from.series_id).map((s) => el("option", { value: s.series_id, text: `${s.name} (${s.series_id})` })));
  duplicate.value = from ? from.duplicate_of || "" : "";

  const nameRows = el("div", { class: "series-rows" });
  const addName = (n = {}) => {
    const row = el("div", { class: "series-row" });
    row.fields = {
      name: textInput(n.name, { class: "grow", placeholder: "As printed", maxlength: "300", "aria-label": "Name" }),
      language: textInput(n.language, { placeholder: "en", maxlength: "16", size: "8", "aria-label": "Language" }),
      role: el("select", { "aria-label": "Current or former" }, el("option", { value: "current", text: "Current" }), el("option", { value: "former", text: "Former" })),
      used_from: textInput(n.used_from, { placeholder: "2004", size: "8", "aria-label": "Used from" }),
      used_to: textInput(n.used_to, { placeholder: "2019", size: "8", "aria-label": "Used to" }),
    };
    row.fields.role.value = n.role || "current";
    row.append(...seriesCells(row.fields), el("button", { type: "button", class: "small", text: "Remove", on: { click: () => row.remove() } }));
    nameRows.append(row);
  };
  (from && from.names.length ? from.names : [{ name: start.name }]).forEach(addName);

  const relationRows = el("div", { class: "series-rows" });
  const addRelation = (r = {}) => {
    const row = el("div", { class: "series-row" });
    row.fields = {
      kind: el("select", { "aria-label": "Relation" }, relationKinds.map((k) => el("option", { value: k, text: SERIES_RELATION_LABELS[k] || k }))),
      other_series: el("select", { "aria-label": "The other series" }, el("option", { value: "", text: "Choose a series…" }), known.filter((s) => !from || s.series_id !== from.series_id).map((s) => el("option", { value: s.series_id, text: `${s.name} (${s.series_id})` }))),
      effective: textInput(r.effective, { placeholder: "2019 or 2019-04-30", size: "16", "aria-label": "When" }),
      evidence_url: el("input", { type: "url", class: "grow", value: r.evidence_url || "", placeholder: "https://…", "aria-label": "Evidence" }),
    };
    row.fields.kind.value = r.kind || relationKinds[0];
    row.fields.other_series.value = r.other_series || "";
    row.append(...seriesCells(row.fields), el("button", { type: "button", class: "small", text: "Remove", on: { click: () => row.remove() } }));
    relationRows.append(row);
  };
  (from ? from.relations : []).forEach(addRelation);

  const read = (rows) => [...rows.children].map((row) => Object.fromEntries(Object.entries(row.fields).map(([key, control]) => [key, control.value.trim()])));
  const send = el("button", { class: "primary", type: "submit", text: from ? "Propose this change" : "Propose the series" });
  const said = el("div", { role: "alert" });
  // The browser's own bubble goes away and says nothing to come back to: each message is on the page.
  const formFields = el("form", { class: "series-form", novalidate: true, on: { submit: async (event) => {
    event.preventDefault();
    // What is missing is said at its own field, and the first one takes the focus.
    const firstName = nameRows.querySelector("input");
    const missing = [!place.disabled && !place.value && [place, "Choose the place the series is from."],
      !languages.value.trim() && [languages, "Give at least one language, for example en."],
      !read(nameRows).some((n) => n.name) && [firstName || nameRows, "Give the series at least one name."],
      !evidence.value.trim() && [evidence, "Give the address where the series and its name were checked."],
      ...[...formFields.querySelectorAll("input[type=url]")].map((field) => !field.validity.valid && [field, "Give the whole web address, starting with https://."]),
    ].filter(Boolean).sort(([a], [b]) => (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1));
    said.replaceChildren();
    formFields.querySelectorAll(".field-error").forEach((e) => e.remove());
    formFields.querySelectorAll("[aria-invalid]").forEach((e) => { e.removeAttribute("aria-invalid"); e.removeAttribute("aria-describedby"); });
    missing.forEach(([field, text], i) => {
      const id = `series-error-${i}`;
      field.setAttribute("aria-invalid", "true"); field.setAttribute("aria-describedby", id);
      field.after(el("span", { class: "field-error", id, text }));
    });
    if (missing.length) {
      missing[0][0].focus({ preventScroll: true });
      return missing[0][0].scrollIntoView({ block: "center" }); // Safari does not bring a focused choice into view
    }
    send.disabled = true;
    const printed = languages.value.split(",").map((code) => code.trim().toLowerCase()).filter(Boolean);
    const refused = await onSend({
      jurisdiction: place.value, kind: kind.value, lifecycle: lifecycle.value,
      languages: printed,
      publisher: publisher.value, evidence_url: evidence.value.trim(), numbering_note: numbering.value, reason: reason.value,
      duplicate_of: duplicate.value || null,
      names: read(nameRows).filter((n) => n.name).map((n) => ({ ...n, language: n.language || printed[0] || "" })), relations: read(relationRows).filter((r) => r.other_series),
    });
    send.disabled = false;
    if (typeof refused === "string") { said.replaceChildren(el("p", { class: "notice warn", text: refused })); said.scrollIntoView({ block: "nearest" }); }
  } } },
  el("div", { class: "editor-grid" },
    seriesField("Place", place, from ? "A series keeps the place it was made for." : null),
    seriesField("Kind", kind),
    seriesField("Languages it is printed in", languages, "Codes with commas between them; the first is the main one."),
    seriesField("Still published?", lifecycle)),
  el("div", { class: "editor-field" }, el("span", { class: "editor-label", text: "Names" }), nameRows,
    el("button", { type: "button", class: "small", text: "Add a name", on: { click: () => addName() } }),
    el("span", { class: "muted small", text: "One current name in each language, and any former names: an old name still finds the series. A name with no language given is in the main one." })),
  seriesField("Publisher (optional)", publisher),
  seriesField("Evidence: where the series and its name were checked", evidence, "An approver cannot check a series without it."),
  seriesField("How it is numbered (optional)", numbering, "For example: numbered by year; supplements have their own numbers."),
  el("div", { class: "editor-field" }, el("span", { class: "editor-label", text: "Relations to other series (optional)" }), relationRows,
    el("button", { type: "button", class: "small", text: "Add a relation", on: { click: () => addRelation() } })),
  seriesField("Is this a duplicate of another series?", duplicate, "A duplicate is kept so its ID still resolves, and is never listed."),
  from ? seriesField("Why the change (optional)", reason) : null,
  said,
  el("p", { class: "editor-actions" }, send, onCancel ? el("button", { type: "button", text: "Cancel", on: { click: onCancel } })
    : el("a", { href: from ? `#/series/${encodeURIComponent(from.series_id)}` : "#/series", text: "Cancel" })));
  return formFields;
}

async function seriesNewView() {
  const turn = ++app.turn;
  setCrumbs(el("a", { href: "#/series", text: "Series" }), "Propose a series");
  const lists = await viewData("/api/series");
  if (turn !== app.turn) return;
  main(el("div", { class: "card" },
    el("h2", { text: "Propose a series" }),
    el("p", { class: "muted", text: "Search the register first: a series that is already there under another name should not be made twice." }),
    seriesForm(lists.data, null, async (body) => {
      const saved = await api("/api/series", { method: "POST", body });
      if (!saved.ok) return message(saved);
      toast("Series proposed: an approver checks it");
      location.hash = `#/series/${encodeURIComponent(saved.data.series_id)}`;
    })));
}

function seriesFacts(revision, nameOf) {
  const line = (label, value) => value ? el("tr", {}, el("th", { scope: "row", text: label }), el("td", {}, value)) : null;
  return el("table", { class: "list series-facts" }, el("tbody", {},
    line("Names", el("ul", { class: "plain" }, revision.names.map((n) => el("li", {}, el("strong", { text: n.name }), ` · ${n.language} · ${n.role}${n.used_from || n.used_to ? ` (${n.used_from || "…"} to ${n.used_to || "…"})` : ""}`)))),
    line("Kind", SERIES_KIND_LABELS[revision.kind] || revision.kind),
    line("Languages", revision.languages.join(", ")),
    line("Publisher", revision.publisher),
    line("Published", revision.lifecycle === "ended" ? "Ended" : "Still published"),
    line("Evidence", revision.evidence_url ? el("a", { href: revision.evidence_url, target: "_blank", rel: "noopener noreferrer", text: revision.evidence_url }) : null),
    line("Numbering", revision.numbering_note),
    line("Relations", revision.relations.length ? el("ul", { class: "plain" }, revision.relations.map((r) => el("li", {}, `${SERIES_RELATION_LABELS[r.kind] || r.kind} `, el("a", { href: `#/series/${encodeURIComponent(r.other_series)}`, text: nameOf(r.other_series) }), r.effective ? ` (${r.effective})` : ""))) : null),
    line("Duplicate of", revision.duplicate_of ? el("a", { href: `#/series/${encodeURIComponent(revision.duplicate_of)}`, text: nameOf(revision.duplicate_of) }) : null),
    line("Reason given", revision.reason)));
}

// What confirming a duplicate does to the publications recorded in it (workbench.series.duplicate_move).
function moveSaid(move, real) {
  const n = (count) => `${count.toLocaleString()} publication${count === 1 ? "" : "s"}`;
  const lines = [
    move.move ? `${n(move.move)} will be moved to ${real}.` : null,
    move.waiting ? `${n(move.waiting)} still waiting for a check will be moved to ${real}, and still wait for it.` : null,
    move.twice ? `${n(move.twice)} will be withdrawn: the same issue is already recorded there for the same record.` : null,
  ].filter(Boolean);
  if (!lines.length) return el("p", { text: "No publication is recorded in it, so nothing is moved." });
  return [el("p", {}, el("strong", { text: "If you confirm this duplicate:" })), el("ul", {}, lines.map((text) => el("li", { text })))];
}

async function seriesOneView(seriesId) {
  const turn = ++app.turn;
  const id = encodeURIComponent(seriesId);
  const [one, lists] = await Promise.all([viewData(`/api/series/${id}`), viewData("/api/series")]);
  if (turn !== app.turn) return;
  const data = one.data, may = data.may;
  app.names = { ...(app.names || {}), ...data.names_of };
  setCrumbs(el("a", { href: "#/series", text: "Series" }), data.name || seriesId);
  const nameOf = (other) => (lists.data.series.find((s) => s.series_id === other) || { name: other }).name;
  const head = data.history[0];
  const inForce = data.history.find((r) => r.revision === data.in_force);
  const mine = head.author === may.email;
  const again = () => route();
  const decide = async (decision, reason = "") => {
    const saved = await api(`/api/series/${id}/decision`, { method: "POST", body: { revision: head.revision, decision, reason } });
    if (!saved.ok) return toast(message(saved));
    toast(saved.data.moved ? "Recorded as a duplicate. Its publications were moved, in your name" : decision === "checked" ? "Series checked, in your name" : decision === "rejected" ? "Proposal rejected" : "Series withdrawn");
    again();
  };
  const slot = el("div");
  const open = (node) => { slot.replaceChildren(node); const first = node.querySelector("textarea, input, select"); if (first) first.focus(); };
  const pending = !head.decision;
  const decisionCard = pending ? el("div", { class: "card draft" },
    el("h3", { text: inForce ? "A change is proposed" : "Proposed" }),
    el("p", {}, `Proposed by ${operatorName(head.author)}, ${ago(head.created_at)}. `,
      mine ? "Another account decides it: an approver." : may.decide_series ? "Compare it with the evidence, then decide." : "It waits for an approver."),
    seriesFacts(head, nameOf),
    data.move ? el("div", { class: "series-move" }, moveSaid(data.move, nameOf(head.duplicate_of))) : null,
    may.decide_series && !mine ? el("p", { class: "editor-actions" },
      el("button", { class: "primary", text: "Confirm as checked", title: "Confirms the series exactly as proposed, in your name", on: { click: () => decide("checked") } }),
      el("button", { class: "danger", text: "Reject…", on: { click: () => open(reasonForm("Reject this proposal", "Reject the proposal", (reason) => decide("rejected", reason))) } }),
      inForce ? el("button", { class: "danger", text: "Withdraw the series…", on: { click: () => open(reasonForm("Withdraw the whole series: nothing can be linked to it afterwards", "Withdraw the series", (reason) => decide("withdrawn", reason))) } }) : null) : null,
    slot) : null;
  main(
    el("div", { class: "card" },
      el("h2", {}, data.name || seriesId, " ", statePill(SERIES_STATE, data.state)),
      el("p", { class: "muted", text: `${seriesId} · ${data.appearances ? `${data.appearances.toLocaleString()} publication${data.appearances === 1 ? "" : "s"} recorded` : "no publications recorded yet"}` }),
      data.duplicates.length ? el("p", {}, "Recorded as duplicates of this one: ", data.duplicates.map((d, i) => [i ? ", " : "", el("a", { href: `#/series/${encodeURIComponent(d)}`, text: d })])) : null,
      inForce ? [el("h3", { text: "In force" }), el("p", { class: "muted small", text: `Checked by ${operatorName(inForce.decision.decided_by)}, ${ago(inForce.decision.decided_at)}.` }), seriesFacts(inForce, nameOf)]
        : el("p", { class: "warn", text: data.state === "withdrawn" ? "This series was withdrawn." : "No revision of this series is checked yet: nothing linked to it is public." })),
    decisionCard,
    may.propose && !pending ? el("details", { class: "card" }, el("summary", { text: "Propose a change to this series" }),
      seriesForm(lists.data, { ...(inForce || head), series_id: seriesId }, async (body) => {
        const saved = await api(`/api/series/${id}`, { method: "POST", body: { ...body, expected_revision: head.revision } });
        if (!saved.ok) return message(saved);
        toast("Change proposed: an approver checks it");
        again();
      })) : null,
    el("div", { class: "card" }, el("h3", { text: "History" }),
      el("table", { class: "list" },
        el("thead", {}, el("tr", {}, ["Revision", "Written by", "Decision", "Reason"].map((h) => el("th", { scope: "col", text: h })))),
        el("tbody", {}, data.history.map((r) => el("tr", {},
          el("td", { text: String(r.revision) }),
          el("td", {}, operatorName(r.author), el("div", { class: "muted small", text: ago(r.created_at) })),
          el("td", {}, r.decision ? [statePill(SERIES_STATE, r.decision.decision), el("div", { class: "muted small", text: `${operatorName(r.decision.decided_by)}, ${ago(r.decision.decided_at)}` })] : statePill(SERIES_STATE, "proposed")),
          el("td", { text: (r.decision && r.decision.reason) || r.reason || "" })))))));
}

async function seriesView(parts) {
  if (parts[0] === "new") return seriesNewView();
  if (parts[0]) return seriesOneView(parts[0]);
  return seriesListView();
}

// --- a record's publications -------------------------------------------------------------------------

// A search box over the register that fills a hidden choice: the series is chosen, never typed.
// Proposes a series in a dialog over the page. Answers the series as the picker lists one, or null.
function proposeSeriesDialog(lists, start) {
  return new Promise((resolve) => {
    let made = null;
    const dialog = el("dialog", { class: "series-dialog", "aria-labelledby": "series-dialog-title" },
      el("h2", { id: "series-dialog-title", text: "Propose a new series" }),
      el("p", { class: "muted", text: "An approver checks it. You can record the publication now: it waits for its series." }),
      seriesForm(lists, null, async (body) => {
        const saved = await api("/api/series", { method: "POST", body });
        if (!saved.ok) return message(saved);
        const names = body.names.map((n) => n.name);
        made = { series_id: saved.data.series_id, name: names[0], names, jurisdiction: body.jurisdiction, kind: body.kind,
          lifecycle: body.lifecycle, duplicate_of: body.duplicate_of, state: "proposed" };
        toast("Series proposed: an approver checks it");
        dialog.close();
      }, { start, onCancel: () => dialog.close() }));
    dialog.addEventListener("close", () => { dialog.remove(); resolve(made); });
    window.addEventListener("hashchange", () => dialog.close(), { once: true });
    document.body.append(dialog);
    dialog.showModal();
  });
}

function seriesPicker(lists, chosen, { offeredNote = null, start = {} } = {}) {
  const known = lists.series;
  // A plain text box and a list of buttons: no listbox roles, which promise arrow keys and a chosen
  // option the list never had. The arrow keys move through the matches all the same, and Esc leaves the
  // words typed (a search box clears them).
  const input = el("input", { type: "text", inputmode: "search", placeholder: "Type part of the series' name", "aria-label": "Series", autocomplete: "off" });
  const list = el("ul", { class: "series-picker", "aria-label": "Matching series" });
  const picked = el("p", { class: "muted small" });
  const box = el("div", { class: "series-pick" }, input, list, picked);
  box.value = chosen || "";
  const show = () => {
    const one = known.find((s) => s.series_id === box.value);
    picked.replaceChildren(one ? el("span", {}, "Chosen: ", el("strong", { text: one.name, tabindex: "-1" }), ` (${one.series_id}) `, statePill(SERIES_STATE, one.state),
      offeredNote && one.series_id === chosen ? ` ${offeredNote}` : "") : "No series chosen yet.");
  };
  const draw = () => {
    const q = input.value.trim().toLowerCase();
    const found = q ? known.filter((s) => !s.duplicate_of && s.state !== "withdrawn" && (s.series_id.includes(q) || s.names.some((n) => n.toLowerCase().includes(q)))).slice(0, 8) : [];
    list.replaceChildren(...found.map((s) => el("li", {}, el("button", { type: "button", class: "small", on: { click: () => { box.value = s.series_id; input.value = ""; draw(); show(); } } },
      el("strong", { text: s.name }), ` · ${SERIES_KIND_LABELS[s.kind] || s.kind} · ${s.jurisdiction}`))));
    if (!q) return;
    // Not in the list: proposed here, over the form being filled in, which keeps what was entered.
    list.append(el("li", { class: "muted small" }, found.length ? "None of these? " : "No series by that name. ",
      el("button", { type: "button", class: "small", text: "Propose a new series", on: { click: async () => {
        const made = await proposeSeriesDialog(lists, { ...start, name: input.value.trim() });
        if (!made) return input.focus();
        known.push(made);
        box.value = made.series_id; input.value = ""; draw(); show();
        picked.querySelector("strong").focus();
      } } })));
  };
  input.addEventListener("input", draw);
  box.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    const buttons = [...list.querySelectorAll("button")];
    if (!buttons.length) return;
    const at = buttons.indexOf(document.activeElement);
    const next = event.key === "ArrowDown" ? at + 1 : at - 1;
    event.preventDefault();
    if (next < 0) input.focus();
    else buttons[Math.min(next, buttons.length - 1)].focus();
  });
  show();
  return box;
}

function publicationFacts(facts) {
  const parts = [facts.name, facts.number && `No. ${facts.number}`, facts.second_number && `also ${facts.second_number}`, facts.volume && `Vol. ${facts.volume}`,
    facts.part, facts.issue, facts.date, facts.pages && `pp. ${facts.pages}`, facts.notice && `notice ${facts.notice}`].filter(Boolean);
  return parts.join(" · ") || "—";
}

function appearanceForm(data, lists, from, pages, onSend) {
  const known = lists.series;
  const tied = from ? from.kind === "tied" : null;
  const kind = el("select", { disabled: Boolean(from) },
    el("option", { value: "tied", text: "The publication in the Details" }), el("option", { value: "extra", text: "A republication or second printing" }));
  kind.value = from ? from.kind : (data.details.tie_allowed && !data.appearances.some((a) => a.kind === "tied") ? "tied" : "extra");
  // A series that has exactly the name the Details print is offered, never chosen silently: it is said so.
  const printedName = (data.details.name || "").trim().toLowerCase();
  const offered = !from && kind.value === "tied" && printedName ? known.filter((s) => !s.duplicate_of && s.state !== "withdrawn" && s.names.some((n) => n.toLowerCase() === printedName)) : [];
  const picker = seriesPicker(lists, from ? from.latest.series_id : offered.length === 1 ? offered[0].series_id : "", {
    offeredNote: offered.length === 1 ? "Offered because it has the name the Details print. Check it is the right series." : null,
    start: { jurisdiction: data.jurisdiction } });
  const f = from ? from.latest.facts || {} : {};
  const facts = {
    name: textInput(f.name, { maxlength: "300" }), number: textInput(f.number), volume: textInput(f.volume), part: textInput(f.part),
    issue: el("select", {}, ISSUE_KINDS.map((k) => el("option", { value: k, text: k || "—" }))),
    date: textInput(f.date, { placeholder: "2019-04-30, 2019-04 or 2019" }), pages: textInput(f.pages), notice: textInput(f.notice),
    url: el("input", { type: "url", value: f.url || "", placeholder: "https://… the official copy" }),
  };
  facts.issue.value = f.issue || "";
  const second = textInput(f.second_number, { placeholder: "e.g. a legal notice number" });
  const e = from ? from.latest.evidence || {} : {};
  const page = el("select", {}, el("option", { value: "", text: "—" }), pages.map((n) => el("option", { value: String(n), text: `Page ${n}` })));
  page.value = e.page ? String(e.page) : "";
  const link = el("input", { type: "url", value: e.url || "", placeholder: "https://… if it is not shown in this document" });
  const capture = el("textarea", { rows: 4, maxlength: "65536", placeholder: "Copy the passage that shows the publication. The review history keeps this text privately." });
  const historic = el("input", { type: "checkbox", checked: from ? from.latest.historic : false });
  const historicReason = el("textarea", { rows: 2, maxlength: "2000" });
  historicReason.value = from ? from.latest.historic_reason : "";
  const reason = el("textarea", { rows: 2, maxlength: "2000" });
  const extraBox = el("div", {},
    el("div", { class: "editor-grid" }, seriesField("Name as printed", facts.name), seriesField("Number", facts.number), seriesField("Volume", facts.volume), seriesField("Part or supplement", facts.part),
      seriesField("Issue", facts.issue), seriesField("Date", facts.date), seriesField("Pages", facts.pages), seriesField("Notice", facts.notice)),
    seriesField("Official copy online (optional)", facts.url));
  const tiedBox = el("div", { class: "hint" },
    data.details.tie_allowed
      ? el("span", {}, "Read from the Details, not copied: ", el("strong", { text: publicationFacts(data.details) }), ". To correct them, correct the Details.")
      : el("span", { class: "warn", text: "The Details name no gazette, journal or law report, so there is nothing to tie to. Record a republication, or correct the Details first." }));
  const sync = () => { const isTied = kind.value === "tied"; extraBox.hidden = isTied; tiedBox.hidden = !isTied; };
  kind.addEventListener("change", sync);
  sync();
  const send = el("button", { class: "primary", type: "submit", text: from ? "Propose this change" : "Propose this publication" });
  return el("form", { class: "series-form", on: { submit: async (event) => {
    event.preventDefault();
    if (!picker.value) return toast("Choose the series first");
    send.disabled = true;
    const given = Object.fromEntries(Object.entries(facts).map(([key, control]) => [key, control.value.trim()]));
    await onSend({
      kind: kind.value, series_id: picker.value, facts: { ...(kind.value === "extra" ? given : {}), second_number: second.value.trim() },
      evidence: link.value.trim() ? { url: link.value.trim(), checked_on: today(), capture: capture.value } : { page: page.value },
      historic: historic.checked, historic_reason: historicReason.value, reason: reason.value,
    });
    send.disabled = false;
  } } },
  tied === null ? seriesField("What is being recorded", kind) : null,
  el("div", { class: "editor-field" }, el("span", { class: "editor-label", text: "Series" }), picker),
  tiedBox, extraBox,
  seriesField("A second number it also carries (optional)", second),
  el("div", { class: "editor-grid wide-pair" },
    seriesField("Where it is shown: a page of this document", page),
    seriesField("…or an address, checked today", link)),
  seriesField("Passage from the checked address (required for a link, up to 64 KiB)", capture),
  el("label", { class: "role-choice" }, historic, el("span", {}, el("strong", { text: "Historic" }), el("span", { class: "muted", text: " · an old publication now being recorded: followers of the series are not told of it as news" }))),
  historicHint(data.recording),
  seriesField("If historic and undated: how it is known to be old", historicReason),
  from ? seriesField("Why the change (optional)", reason) : null,
  el("p", { class: "editor-actions" }, send));
}

// Whether a historic mark will be honoured for this record, as the last publishing run left it. The
// run decides; this says what to expect.
function historicHint(recording) {
  const r = recording || {};
  const day = (value) => new Date(value).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
  if (!r.start_at) return el("p", { class: "hint", text: "Series recording has not begun. Publications checked before it begins are taken as they stand, and nobody is told of them as news." });
  if (r.historic_honoured) return el("p", { class: "hint", text: `This record was public before series recording began on ${day(r.start_at)}. A historic mark is honoured if the printed date is before that day, or an approver checks an undated one.` });
  return el("p", { class: "hint warn", text: `This record was not public when series recording began on ${day(r.start_at)}. A historic mark is ignored: followers of the series are told of this publication.` });
}

async function publicationsView(actId) {
  const id = encodeURIComponent(actId);
  const turn = ++app.turn;
  const [listing, doc, register] = await Promise.all([viewData(`/api/documents/${id}/publications`), viewData(`/api/documents/${id}`), viewData("/api/series")]);
  if (turn !== app.turn) return;
  const data = listing.data, may = data.may, lists = register.data;
  app.names = { ...(app.names || {}), ...data.names };
  setCrumbs(el("a", { href: "#/", text: "Documents" }), el("a", { href: `#/doc/${id}`, text: doc.data.act.title }), "Publications");
  const pages = doc.data.pages.map((p) => p.page);
  const again = () => route();
  const propose = async (body, from) => {
    const saved = await api(`/api/documents/${id}/publications`, { method: "POST",
      body: from ? { ...body, occurrence_id: from.occurrence_id, expected_revision: from.latest.revision } : body });
    if (!saved.ok) return toast(message(saved));
    toast("Publication proposed: another account checks it");
    again();
  };
  const cards = data.appearances.map((a) => {
    const head = a.latest, mine = head.author === may.email;
    const pending = !head.decision;
    const canDecide = pending && !mine && may.decide && (!a.needs_approver || may.approver);
    const slot = el("div");
    const open = (node) => { slot.replaceChildren(node); const first = node.querySelector("textarea, input, select"); if (first) first.focus(); };
    const decide = async (decision, reason = "", confidential = false) => {
      const saved = await api(`/api/documents/${id}/publications/${encodeURIComponent(a.occurrence_id)}/decision`, { method: "POST", body: { revision: head.revision, decision, reason, confidential } });
      if (!saved.ok) return toast(message(saved));
      toast(decision === "checked" ? "Publication checked, in your name" : decision === "rejected" ? "Proposal rejected" : "Publication withdrawn");
      again();
    };
    const shownFacts = a.kind === "tied" ? { ...data.details, second_number: (head.facts || {}).second_number } : head.facts || {};
    const evidence = head.evidence || {};
    const told = a.publishing && (PUBLISHING_OUTCOME[a.publishing.outcome] || ["low", "Not published", "The last run left it out."]);
    const why = a.state === "waiting_series" ? "Its series is not checked yet: an approver checks the series first."
      : a.state === "details_changed" ? "The Details' publication changed after this was proposed. Propose it again so the check is of what the Details say now."
      : a.state === "series_rejected" ? "Its series was rejected or withdrawn. Propose it again with the right series."
      : pending && mine ? "You proposed this: another account checks it."
      : pending && a.needs_approver && !may.approver ? "A republication, and a historic mark with no printed date, are checked by an approver."
      : null;
    return el("div", { class: `card${pending ? " draft" : ""}` },
      el("h3", {}, a.series ? el("a", { href: `#/series/${encodeURIComponent(a.series.series_id)}`, text: a.series.name }) : head.series_id, " ", statePill(APPEARANCE_STATE, a.state),
        " ", pill("low", a.kind === "tied" ? "From the Details" : "Republication"), head.historic ? pill("low", "Historic") : null, told ? [" ", statePill(PUBLISHING_OUTCOME, a.publishing.outcome)] : null),
      el("p", {}, publicationFacts(shownFacts)),
      el("p", { class: "muted small" }, `Proposed by ${operatorName(head.author)}, ${ago(head.created_at)} · shown `,
        evidence.url ? el("a", { href: evidence.url, target: "_blank", rel: "noopener noreferrer", text: `at ${evidence.url} (checked ${evidence.checked_on})` })
          : el("a", { href: `#/doc/${id}/page/${evidence.page}`, text: `on page ${evidence.page}` }),
        head.decision ? ` · ${head.decision.decision} by ${operatorName(head.decision.decided_by)}, ${ago(head.decision.decided_at)}${head.decision.reason ? `: ${head.decision.reason}` : ""}` : ""),
      evidence.capture ? el("details", {}, el("summary", { text: "Saved passage from the checked address" }),
        el("p", { class: "saved-passage", text: evidence.capture })) : null,
      why ? el("p", { class: "warn", text: why }) : null,
      told ? el("p", { class: told[2] ? "warn" : "muted small" }, told[2] ? `${told[2]} ` : "", el("span", { class: "muted small", text: `Last publishing run: ${ago(a.publishing.at)}.` })) : null,
      canDecide ? el("p", { class: "editor-actions" },
        a.state === "waiting_check" ? el("button", { class: "primary", text: "Confirm as checked", title: "Confirms the publication exactly as proposed, in your name", on: { click: () => decide("checked") } }) : null,
        el("button", { class: "danger", text: "Reject…", on: { click: () => open(reasonForm("Reject this proposal", "Reject the proposal", (reason) => decide("rejected", reason))) } }),
        a.in_force && may.approver ? el("button", { class: "danger", text: "Withdraw…", on: { click: () => open(reasonForm("Withdraw this publication from the record", "Withdraw the publication", (reason, secret) => decide("withdrawn", reason, secret), { confidential: true })) } }) : null) : null,
      slot,
      may.propose ? el("details", {}, el("summary", { text: pending ? "Propose it again, changed" : "Propose a change or a withdrawal" }),
        el("p", { class: "muted small", text: "To withdraw a checked publication, propose it again with the reason; an approver then withdraws it." }),
        appearanceForm(data, lists, a, pages, (body) => propose(body, a))) : null,
      a.history.length > 1 ? el("details", {}, el("summary", { text: `History (${a.history.length} revisions)` }),
        el("ul", { class: "plain" }, a.history.map((r) => el("li", {}, `Revision ${r.revision} by ${operatorName(r.author)}, ${ago(r.created_at)}: `,
          r.decision ? `${r.decision.decision} by ${operatorName(r.decision.decided_by)}${r.decision.reason ? ` (${r.decision.reason})` : ""}` : "waiting")))) : null);
  });
  main(
    el("div", { class: "card" },
      el("h2", { text: "Publications" }),
      el("p", { class: "muted", text: "The series this record was published in. Kept apart from the Details: saving here never takes an approved text down, and the document's approval does not wait for it." }),
      el("p", {}, el("strong", { text: "The Details say: " }), data.details.name ? publicationFacts(data.details) : "no publication yet.", " ",
        el("a", { href: `#/doc/${id}/details`, text: "Open the Details" }))),
    ...(cards.length ? cards : [el("div", { class: "card" }, el("p", { class: "muted", text: may.propose ? "No publication is recorded for this record yet. Record the one its Details name below." : "No publication is recorded for this record yet." }))]),
    // With one recorded already, a further one is the rarer case: it waits behind its heading.
    may.propose ? (cards.length
      ? el("details", { class: "card" }, el("summary", { text: "Record another publication of this record" }), appearanceForm(data, lists, null, pages, (body) => propose(body, null)))
      : el("div", { class: "card" }, el("h3", { text: "Record a publication" }), appearanceForm(data, lists, null, pages, (body) => propose(body, null)))) : null);
}
