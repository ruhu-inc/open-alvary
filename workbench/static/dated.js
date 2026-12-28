"use strict";

// Wording by date (M9b; Q04.3, Q04.4): a work's dated reviews, the mappings that join one provision across
// two editions, and its coverage statements. One account proposes and another, an approver stating their
// role, approves or rejects; an approved item is withdrawn, never edited. Nothing here is public, and
// nothing here turns the public date control on.
// Uses app.js's helpers (el, api, main, toast, setCrumbs, pill, message, ago, operatorName, viewData,
// choice, labelOf, historyList, sourcePanel, plural). No inline handlers or styles (strict CSP).

const DATED_STATE = {
  proposed: ["warn", "Waiting for an approver"], approved: ["ok", "Approved"],
  rejected: ["high", "Rejected"], withdrawn: ["high", "Withdrawn"],
};
const DATED_KINDS = [["consolidation", "Consolidated text"], ["original", "Text as first made"], ["translation", "Translation"]];
const DATED_RESULTS = [
  ["reviewed", "These words answer for these days"],
  ["incomplete", "Not every amendment is covered: show the words with a warning"],
  ["no_consolidation", "No consolidated wording exists for these days"],
  ["language_gap", "No wording in this language for these days"],
];
const DATED_AUTHORITY = [["authoritative", "Authoritative text"], ["translation", "Translation, not authoritative"], ["unstated", "The source does not say"]];
const DATED_ENDS = [["open", "Still in effect: no end"], ["known", "Ended on a known day"], ["unknown", "The end is not known"]];

const datedDay = (iso) => new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const datedToday = () => new Date().toISOString().slice(0, 10);
const datedDate = (value, more = {}) => el("input", { type: "date", value: value || "", ...more });
const datedText = (more = {}) => el("input", { type: "text", autocomplete: "off", ...more });
// A labelled control: the label names it and nothing else does (a label that wraps a list also reads out
// the list's chosen line), and the hint is its description.
const datedGroup = (title, ...children) => el("fieldset", { class: "dated-group" }, el("legend", { text: title }), ...children);

// An edition by its title, with its ID where another edition of the work has the same title.
const datedEdition = (editions, e) => `${e.title || e.document}${e.language ? ` (${e.language})` : ""}${editions.some((o) => o !== e && (o.title || o.document) === (e.title || e.document)) ? ` · ${e.document}` : ""}`;

// What a review answers on the days around its edges: the check read before saving and before approving.
function datedReach(rows) {
  return el("table", { class: "dated-reach" },
    el("caption", { text: "What this review answers, day by day" }),
    el("thead", {}, el("tr", {}, el("th", { scope: "col", text: "Day" }), el("th", { scope: "col", text: "Answer" }))),
    el("tbody", {}, rows.map((r) => el("tr", {}, el("th", { scope: "row", text: datedDay(r.day) }), el("td", { text: r.answer })))));
}

// Chooses one provision of one approved, public edition. The reviewer never types an ID or a hash: the
// server reads the edition as it stands and names the provision by its own bytes. The day the edition
// was published is stated once: after an approval it is filled in and cannot be changed here.
function datedPicker(editions, { label, other = false, hint = "" } = {}) {
  const edition = el("select", {},
    el("option", { value: "", text: editions.length ? "Choose an edition" : "No edition of this work is listed" }),
    editions.map((e) => el("option", { value: e.document, disabled: !e.usable, text: `${datedEdition(editions, e)}${e.usable ? "" : ` — ${e.why}`}` })));
  const otherId = other ? datedText({ placeholder: "A document's ID, such as the amending law's" }) : null;
  const provision = el("select", { disabled: true }, el("option", { value: "", text: "Choose the edition first" }));
  const words = el("blockquote", { class: "muted dated-words", hidden: true });
  const problem = el("p", { class: "warn", role: "alert", hidden: true });
  const day = datedDate("", { max: datedToday() });
  const dayField = field(`${label}: the edition was published on`, day, " ");
  const dayHint = dayField.querySelector(".small");
  const known = (doc) => (editions.find((e) => e.document === doc) || {}).published || "";
  const setDay = (doc) => {
    day.value = known(doc);
    day.readOnly = Boolean(day.value);
    dayHint.textContent = day.value ? "Already approved for this edition." : "As the edition prints it or its source records it. An approver confirms it.";
  };
  setDay("");
  let offered = [], held = "", asked = 0;
  const show = () => {
    const one = offered.find((p) => p.locator === provision.value);
    words.hidden = !one;
    words.textContent = one ? `${one.words}${one.words.length >= 400 ? "…" : ""}` : "";
  };
  const load = async (doc) => {
    const turn = ++asked;
    held = ""; offered = []; problem.hidden = true; words.hidden = true;
    setDay(doc);
    provision.disabled = true;
    provision.replaceChildren(el("option", { value: "", text: doc ? "Loading its provisions…" : "Choose the edition first" }));
    if (!doc) return;
    const result = await api(`/api/documents/${encodeURIComponent(doc)}/dated/provisions`);
    if (turn !== asked) return;
    if (!result.ok) {
      provision.replaceChildren(el("option", { value: "", text: "This edition cannot be used" }));
      problem.textContent = message(result); problem.hidden = false;
      return;
    }
    held = doc; offered = result.data.provisions;
    provision.replaceChildren(el("option", { value: "", text: "Choose a provision" }),
      ...offered.map((p) => el("option", { value: p.locator, text: `${p.label || p.heading || p.locator}${p.label && p.heading ? ` — ${p.heading}` : ""}${p.page ? ` (page ${p.page})` : ""}` })));
    provision.disabled = false;
  };
  edition.addEventListener("change", () => { if (otherId) otherId.value = ""; load(edition.value); });
  if (otherId) otherId.addEventListener("change", () => { edition.value = ""; load(otherId.value.trim()); });
  provision.addEventListener("change", show);
  const node = el("div", { class: "dated-picker" },
    field(`${label}: the edition`, edition, hint),
    otherId ? field("Or a document of another work", otherId, "For a provision of another law, such as the amending Act.") : null,
    field(`${label}: the provision`, provision), words, dayField, problem);
  const chosen = () => Boolean((otherId && otherId.value.trim()) || edition.value);
  return {
    node,
    value: () => (held && provision.value && day.value ? { document: held, locator: provision.value, published: day.value } : null),
    // What is still to give, where the picker was started but not finished ("" when empty or complete).
    missing: () => (!chosen() ? "" : !held ? "choose an edition that can be used" : !provision.value ? "choose the provision" : !day.value ? "give the day the edition was published" : ""),
    picked: () => offered.find((p) => p.locator === provision.value) || null,
    focus: () => (!held ? edition : !provision.value ? provision : day).focus(),
    onPick: (fn) => provision.addEventListener("change", fn),
  };
}

// The steps after a proposal, the same for a review, a mapping and a coverage statement.
function datedActions(item, { path, key, noun, canApprove, mine, redraw }) {
  const problem = el("p", { class: "warn", role: "alert", hidden: true });
  const fail = (text) => { problem.textContent = text; problem.hidden = false; };
  const role = datedText({ maxlength: "300" });
  const why = el("textarea", { rows: 2, maxlength: "2000" });
  const send = async (status, done, button) => {
    problem.hidden = true;
    if (status === "approved" && !role.value.trim()) { role.focus(); return fail("State your role and qualification for this decision."); }
    if (status !== "approved" && !why.value.trim()) { why.focus(); return fail("Say why, for the record."); }
    button.disabled = true;
    const body = { [key]: item[key], expected_revision: item.revision, status, approver_role: role.value, comment: why.value };
    const result = await api(path, { method: "POST", body });
    button.disabled = false;
    if (!result.ok) return fail(message(result));
    toast(done);
    redraw();
  };
  const out = [];
  if (item.status === "proposed" && canApprove && !mine) out.push(
    field("Your role and qualification", role, "Recorded with the approval, for example: Editor, legislation; called to the bar of the jurisdiction."),
    el("p", { class: "editor-actions" },
      el("button", { class: "primary", text: `Approve this ${noun}`, on: { click: (e) => send("approved", "Approved and recorded in your name", e.currentTarget) } })),
    el("details", { class: "finding-more" }, el("summary", { text: `Reject this ${noun}` }),
      field("Why", why, "Kept in the record. A rejected proposal is never used."),
      el("p", { class: "editor-actions" }, el("button", { class: "danger", text: "Reject", on: { click: (e) => send("rejected", "Rejected", e.currentTarget) } }))));
  if (item.status === "proposed" && mine) out.push(el("p", { class: "muted", text: `You proposed this ${noun}. Another account approves or rejects it.` }));
  if (item.status === "proposed" && !mine && !canApprove) out.push(el("p", { class: "muted", text: "Approving needs the approver role." }));
  if (item.status === "approved" && canApprove) out.push(
    el("details", { class: "finding-more" }, el("summary", { text: `Withdraw this ${noun}` }),
      el("p", { class: "muted", text: `An approved ${noun} is never edited. Withdraw it; a different conclusion is a new proposal.` }),
      field("Why", why),
      el("p", { class: "editor-actions" }, el("button", { class: "danger small", text: "Withdraw", on: { click: (e) => send("withdrawn", "Withdrawn", e.currentTarget) } }))));
  out.push(problem, historyList(item));
  return out;
}

// On the work queue: the approved dated reviews and coverage statements whose review day has passed or
// comes within 30 days. Each answers nothing once overdue, so it is work to do. Empty when there is none.
function datedDueNotice() {
  const box = el("div", { class: "dated-due" });
  api("/api/dated/due").then((result) => {
    if (!result.ok || !result.data.items.length) return;
    const items = result.data.items, late = items.filter((i) => i.overdue).length;
    box.append(el("div", { class: "card" },
      el("h3", { text: "Wording by date: reviews due" }),
      el("p", { class: "muted", text: `${late ? `${plural(late, "is", "are")} overdue and ${late === 1 ? "answers" : "answer"} nothing until reviewed again. ` : ""}Propose a new review or statement to replace each one.` }),
      el("ul", {}, items.map((i) => el("li", {},
        i.overdue ? pill("high", "Overdue") : pill("warn", "Due soon"), " ",
        el("a", { href: `#/doc/${encodeURIComponent(i.document)}/dated`, text: `${i.what} — ${i.work}` }),
        ` · review due ${datedDay(i.review_due)}`)))));
  }).catch(() => {});
  return box;
}

async function datedView(actId) {
  const id = encodeURIComponent(actId);
  const turn = ++app.turn, address = location.hash;
  const [listing, doc] = await Promise.all([api(`/api/documents/${id}/dated`), viewData(`/api/documents/${id}`)]);
  if (turn !== app.turn) return;
  if (!listing.ok) return main(el("p", { role: "alert", text: message(listing) }));
  const data = listing.data;
  app.names = { ...(app.names || {}), ...data.names };
  setCrumbs(el("a", { href: "#/", text: "Documents" }), el("a", { href: `#/doc/${id}`, text: doc.data.act.title }),
    el("a", { href: `#/doc/${id}/changes`, text: "Status and changes" }), "Wording by date");
  const original = sourcePanel(actId, doc.data.pages.map((p) => p.page), doc.data.source || {}, 1);
  const roles = (app.me && app.me.roles) || [], agent = Boolean(app.me && app.me.agent);
  const canPropose = roles.includes("reviewer") && !agent, canApprove = roles.includes("approver") && !agent;
  const isMine = (email) => Boolean(app.me && app.me.email && email && app.me.email.toLowerCase() === email.toLowerCase());
  const redraw = () => { if (location.hash === address) datedView(actId); };
  const base = `/api/documents/${id}/dated`;
  const head = (item, extra) => el("div", { class: "editor-head" }, pill(...DATED_STATE[item.status]), ...(extra || []),
    el("span", { class: "muted", text: `revision ${item.revision} by ${operatorName(item.author)}, ${ago(item.at)}${item.comment ? ` — ${item.comment}` : ""}` }));
  const people = (held) => `Proposed by ${operatorName(held.proposed_by)}${held.approval ? `. Approved by ${operatorName(held.approval.approved_by)} (${held.approval.approver_role})` : ""}.`;
  const pinText = (pin) => `${pin.label} of ${pin.document} (published ${datedDay(pin.published)})`;
  const approvedMappings = data.mappings.filter((m) => m.status === "approved");

  const reviewCard = (item) => {
    const r = item.review;
    const end = r.end_state === "known" ? `to the day before ${datedDay(r.ends_on)}` : r.end_state === "open" ? "with no end" : "to an end that is not known";
    const more = [
      r.supersedes ? `Replaces review ${r.supersedes}.` : "",
      r.previous ? `Joined to ${pinText(r.previous)} by an approved mapping.` : "",
      r.fallback ? `If its support goes: ${pinText(r.fallback)}.` : "",
      r.translation ? `Translation shown: ${pinText(r.translation)}.` : "",
      (r.requires || []).length ? `Also rests on: ${r.requires.map(pinText).join("; ")}.` : "",
      r.absent_change ? `Does not include the change by ${pinText(r.absent_change.amendment)}, in effect from ${datedDay(r.absent_change.effective)}.` : "",
    ].filter(Boolean);
    return el("div", { class: `card editor-card status-${item.status}` },
      head(item, item.overdue ? [pill("high", "Overdue for review")] : []),
      el("p", {}, el("strong", { text: r.component }), ` — ${r.reference}`),
      el("p", { text: `${labelOf(DATED_RESULTS, r.result)}. In effect from ${datedDay(r.starts_on)} ${end}. Reviewed through ${datedDay(r.reviewed_through)}; next review due ${datedDay(r.review_due)}.` }),
      el("p", { class: "muted", text: `Rests on ${pinText(r.selected)}: ${labelOf(DATED_KINDS, r.kind).toLowerCase()}, ${labelOf(DATED_AUTHORITY, r.authority).toLowerCase()}. Programme: ${r.programme}.` }),
      more.length ? el("p", { class: "muted", text: more.join(" ") }) : null,
      item.overdue ? el("p", { class: "warn", text: "Its review day has passed, so it answers nothing until it is reviewed again: propose a new review that replaces it." }) : null,
      datedReach(item.reach),
      el("p", { class: "muted", text: `${people(r)} Reviewer's role: ${r.reviewer_role}.` }),
      ...datedActions(item, { path: `${base}/reviews`, key: "dated_review_id", noun: "review", canApprove, mine: isMine(r.proposed_by), redraw }));
  };

  const mappingCard = (item) => {
    const m = item.mapping;
    return el("div", { class: `card editor-card status-${item.status}` }, head(item),
      el("p", {}, el("strong", { text: m.component }), ` (${m.language})`),
      el("p", { text: `${pinText(m.from_pin)} is the same provision as ${pinText(m.to_pin)}.` }),
      el("p", { class: "muted", text: people(m) }),
      ...datedActions(item, { path: `${base}/mappings`, key: "mapping_id", noun: "mapping", canApprove, mine: isMine(m.proposed_by), redraw }));
  };

  const coverageCard = (item) => {
    const c = item.coverage, n = c.inventory.length;
    return el("div", { class: `card editor-card status-${item.status}` },
      head(item, [item.overdue ? pill("high", "Overdue for review") : null, item.stale ? pill("high", "Out of date") : null].filter(Boolean)),
      el("p", { text: `The changes to this work were ${c.state === "incomplete" ? "checked in part" : "checked"}${c.since ? ` from ${datedDay(c.since)}` : ""} up to ${datedDay(c.cutoff)}${c.language ? `, for readers of the ${c.language} text only` : ""}; next review due ${datedDay(c.review_due)}.` }),
      (c.exclusions || []).length ? el("div", {}, el("p", { text: "Not checked, as readers are told:" }), el("ul", {}, c.exclusions.map((text) => el("li", { text })))) : null,
      el("p", { class: "muted", text: `${n === 0 ? "No reviewed change was held when it was made" : `Bound to the ${plural(n, "reviewed change", "reviewed changes")} held when it was made`}. Rests on ${c.evidence.document}. Programme: ${c.programme}.` }),
      item.stale ? el("p", { class: "warn", text: "The reviewed changes held for this work are no longer the ones this statement lists, so it tells readers nothing. Propose a new statement." }) : null,
      el("p", { class: "muted", text: people(c) }),
      ...datedActions(item, { path: `${base}/coverage`, key: "coverage_id", noun: "statement", canApprove, mine: isMine(c.proposed_by), redraw }));
  };

  const reviewForm = () => {
    const selected = datedPicker(data.editions, { label: "Rests on", hint: "Only an approved edition whose text is public can be relied on." });
    const component = datedText({ maxlength: "200", required: true });
    const reference = datedText({ maxlength: "300", required: true });
    selected.onPick(() => { const p = selected.picked(); if (p && !component.value) component.value = p.label || p.heading || ""; });
    const kind = choice(DATED_KINDS, "consolidation"), result = choice(DATED_RESULTS, "reviewed"), authority = choice(DATED_AUTHORITY, "authoritative");
    const starts = datedDate("", { required: true }), endState = choice(DATED_ENDS, "open"), ends = datedDate("");
    const endsField = field("It ended on", ends, "The first day it no longer applied.");
    endsField.hidden = true;
    endState.addEventListener("change", () => { endsField.hidden = endState.value !== "known"; if (endsField.hidden) ends.value = ""; });
    const through = datedDate(datedToday(), { required: true }), due = datedDate("", { required: true });
    const programme = datedText({ maxlength: "200", required: true }), role = datedText({ maxlength: "300", required: true });
    const approvedReviews = data.reviews.filter((r) => r.status === "approved");
    const supersedes = el("select", {}, el("option", { value: "", text: "None" }),
      approvedReviews.map((r) => el("option", { value: r.dated_review_id, text: `${r.review.component}, from ${datedDay(r.review.starts_on)} (${r.review.selected.document})` })));
    const mapping = el("select", {}, el("option", { value: "", text: approvedMappings.length ? "None" : "No approved mapping yet" }),
      approvedMappings.map((m) => el("option", { value: m.mapping_id, text: `${m.mapping.component}: ${pinText(m.mapping.from_pin)} → ${pinText(m.mapping.to_pin)}` })));
    const fallback = datedPicker(data.editions, { label: "Fallback" });
    const translation = datedPicker(data.editions, { label: "Translation" });
    // Every instrument the review also rests on, one picker each, and always one empty to fill next.
    const supports = [];
    const supportsNode = el("div", { class: "dated-supports" });
    const addSupport = () => {
      const n = supports.length + 1, picker = datedPicker(data.editions, { label: n === 1 ? "Also rests on" : `Also rests on (${n})`, other: true });
      supports.push(picker);
      supportsNode.append(picker.node);
      return picker;
    };
    addSupport();
    const moreSupport = el("button", { type: "button", class: "small", text: "Add another supporting provision", on: { click: () => addSupport().focus() } });
    const amendment = datedPicker(data.editions, { label: "Change not included", other: true });
    const effective = datedDate("");
    const problem = el("p", { class: "warn", role: "alert", hidden: true });
    const outcome = el("div", { class: "dated-preview", "aria-live": "polite" });
    const fail = (text, focus) => { problem.textContent = text; problem.hidden = false; if (focus) focus.focus(); };
    const stated = () => {
      const pin = selected.value();
      if (!pin) return fail(`Rests on: ${selected.missing() || "choose the edition and the provision"}.`, selected) || null;
      for (const [name, picker] of [["Fallback", fallback], ["Translation", translation], ...supports.map((picker, i) => [i ? `Also rests on (${i + 1})` : "Also rests on", picker]), ["Change not included", amendment]])
        if (picker.missing()) return fail(`${name}: ${picker.missing()}.`, picker) || null;
      if (endState.value === "known" && !ends.value) return fail("It ended on: give the day, or choose another ending.", ends) || null;
      if (Boolean(amendment.value()) !== Boolean(effective.value)) return fail("Change not included: give both the amending provision and the day it took effect.", effective) || null;
      const joined = approvedMappings.find((m) => m.mapping_id === mapping.value);
      return {
        component: component.value.trim(), reference: reference.value.trim(), starts_on: starts.value, end_state: endState.value,
        ends_on: endState.value === "known" ? ends.value : null, reviewed_through: through.value, review_due: due.value,
        authority: authority.value, programme: programme.value.trim(), kind: kind.value, result: result.value,
        reviewer_role: role.value.trim(), selected: pin, supersedes: supersedes.value || null,
        mapping: joined ? joined.mapping_id : null,
        previous: joined ? { document: joined.mapping.from_pin.document, locator: joined.mapping.from_pin.locator, published: joined.mapping.from_pin.published } : null,
        fallback: fallback.value(), translation: translation.value(), requires: supports.map((picker) => picker.value()).filter(Boolean),
        absent_change: amendment.value() ? { amendment: amendment.value(), effective: effective.value } : null,
      };
    };
    const send = async (preview, button) => {
      problem.hidden = true;
      if (!form.reportValidity()) return;
      const review = stated();
      if (!review) return;
      button.disabled = true;
      const sent = await api(`${base}/reviews/proposals`, { method: "POST", body: { review, preview } });
      button.disabled = false;
      if (!sent.ok) return fail(message(sent));
      if (!preview) { toast("Proposed: another account approves it"); return redraw(); }
      outcome.replaceChildren(
        sent.data.conflict ? el("p", { class: "warn", role: "alert", text: sent.data.conflict }) : el("p", { class: "muted", text: "No approved review answers for the same days." }),
        datedReach(sent.data.reach));
    };
    const form = el("form", { class: "card editor-card status-new", novalidate: false, on: { submit: (event) => { event.preventDefault(); send(false, propose); } } },
      el("h3", { text: "Propose a dated review" }),
      el("p", { class: "muted", text: "Say which edition's words answer for a provision, for which days, and how far you checked. A reader is told nothing for a day no approved review reaches." }),
      datedGroup("The provision", selected.node,
        field("Name of the provision", component, "As it is cited across editions, such as section 12. Reviews of one provision share this name."),
        field("How it is cited", reference, "The full citation a reader would see.")),
      datedGroup("The days it answers for",
        field("In effect from", starts, "The first day these words applied."),
        field("Its end", endState), endsField,
        field("Reviewed through", through, "The last day you checked. Nothing is answered for a later day."),
        field("Next review due", due, "After this day the review answers nothing until it is reviewed again.")),
      datedGroup("What the review found",
        field("Finding", result), field("Kind of text", kind), field("Standing of the text", authority)),
      datedGroup("The review",
        field("Programme", programme, "The review programme this belongs to."),
        field("Your role", role, "Recorded with the proposal, for example: Reviewer, legislation.")),
      el("details", { class: "finding-more" }, el("summary", { text: "More: replacing a review, joining an earlier edition, supporting provisions" }),
        field("Replaces this approved review", supersedes, "The replaced review stops answering when this one is approved and staged."),
        field("Joined to the earlier edition by this mapping", mapping, "An approved mapping that ends at the provision chosen above."),
        fallback.node, translation.node, supportsNode, el("p", {}, moreSupport), amendment.node,
        field("That change took effect on", effective)),
      problem, outcome);
    const check = el("button", { type: "button", text: "Check what a reader would be told", on: { click: (e) => send(true, e.currentTarget) } });
    const propose = el("button", { class: "primary", type: "submit", text: "Propose this review" });
    form.append(el("p", { class: "editor-actions" }, check, " ", propose));
    return form;
  };

  const mappingForm = () => {
    const component = datedText({ maxlength: "200", required: true });
    const from = datedPicker(data.editions, { label: "Earlier edition" }), to = datedPicker(data.editions, { label: "Later edition" });
    to.onPick(() => { const p = to.picked(); if (p && !component.value) component.value = p.label || p.heading || ""; });
    const problem = el("p", { class: "warn", role: "alert", hidden: true });
    const submit = el("button", { class: "primary", type: "submit", text: "Propose this mapping" });
    return el("form", { class: "card editor-card status-new", on: { submit: async (event) => {
      event.preventDefault();
      problem.hidden = true;
      const fail = (text, picker) => { problem.textContent = text; problem.hidden = false; if (picker) picker.focus(); };
      if (!from.value()) return fail(`Earlier edition: ${from.missing() || "choose the edition and the provision"}.`, from);
      if (!to.value()) return fail(`Later edition: ${to.missing() || "choose the edition and the provision"}.`, to);
      submit.disabled = true;
      const sent = await api(`${base}/mappings/proposals`, { method: "POST", body: { mapping: { component: component.value.trim(), from_pin: from.value(), to_pin: to.value() } } });
      submit.disabled = false;
      if (!sent.ok) return fail(message(sent));
      toast("Proposed: another account approves it");
      redraw();
    } } },
      el("h3", { text: "Propose a mapping" }),
      el("p", { class: "muted", text: "Says that a provision of an earlier edition is the same provision in a later one, even where its number changed. A review joins two editions only through an approved mapping. For a provision that was divided, or that joins several, propose one mapping for each part, each with its own name: readers are then offered every part and none is chosen for them." }),
      from.node, to.node, field("Name of the provision", component, "The name its reviews use."),
      problem, el("p", { class: "editor-actions" }, submit));
  };

  const coverageForm = () => {
    const programme = datedText({ maxlength: "200", required: true });
    const cutoff = datedDate(datedToday(), { required: true }), due = datedDate("", { required: true });
    const records = data.editions.filter((e) => e.record_public);
    const evidence = el("select", {}, el("option", { value: "", text: records.length ? "Choose a document" : "No public document of this work" }),
      records.map((e) => el("option", { value: e.document, text: datedEdition(data.editions, e) })));
    const other = datedText({ placeholder: "A document's ID" });
    const state = choice([["complete", "Everything in its scope was checked"], ["incomplete", "Some of it was not checked"]], "complete");
    const since = datedDate("");
    const languages = [...new Set(data.editions.map((e) => e.language).filter(Boolean))];
    const language = el("select", {}, el("option", { value: "", text: "Every language" }), languages.map((l) => el("option", { value: l, text: l })));
    const exclusions = el("textarea", { rows: 3 });
    const problem = el("p", { class: "warn", role: "alert", hidden: true });
    const submit = el("button", { class: "primary", type: "submit", text: "Propose this statement" });
    const n = data.events.length;
    return el("form", { class: "card editor-card status-new", on: { submit: async (event) => {
      event.preventDefault();
      problem.hidden = true;
      const document = other.value.trim() || evidence.value;
      if (!document) { problem.textContent = "It rests on: choose the document the check rests on."; problem.hidden = false; return evidence.focus(); }
      const left = exclusions.value.split("\n").map((line) => line.trim()).filter(Boolean);
      if (state.value === "incomplete" && !left.length) { problem.textContent = "Not checked: say what was left out."; problem.hidden = false; return exclusions.focus(); }
      submit.disabled = true;
      const sent = await api(`${base}/coverage/proposals`, { method: "POST", body: { coverage: { programme: programme.value.trim(), cutoff: cutoff.value, review_due: due.value, evidence: { document },
        state: state.value, since: since.value || null, language: language.value || null, exclusions: left } } });
      submit.disabled = false;
      if (!sent.ok) { problem.textContent = message(sent); problem.hidden = false; return; }
      toast("Proposed: another account approves it");
      redraw();
    } } },
      el("h3", { text: "Propose a coverage statement" }),
      el("p", { class: "muted", text: "Says the changes later laws made to this work were all looked for, up to a day. It tells readers nothing more than that, and nothing at all once a change is added or its review day passes." }),
      el("p", { text: n === 0 ? "No reviewed change is held for this work: the statement will say none was found." : `The statement will be bound to the ${plural(n, "reviewed change", "reviewed changes")} now held for this work.` }),
      field("What was checked", state, "Any gap you know of makes it a part check. Readers are then never told that no changes are recorded."),
      field("Not checked, one on each line", exclusions, "Readers are shown these words. Name sources or years, never people."),
      field("Changes checked from", since, "Leave empty if you looked from the day the law was made."),
      field("Changes checked up to", cutoff), field("Next review due", due),
      field("For readers of", language),
      field("It rests on", evidence, "The public record the check rests on, such as the official index of amendments."),
      field("Or a document of another work", other),
      field("Programme", programme),
      problem, el("p", { class: "editor-actions" }, submit));
  };

  const section = (title, hint, items, card, empty, form) => el("section", { class: "dated-section" },
    el("div", { class: "card" }, el("h3", { text: title }), el("p", { class: "muted", text: hint }),
      items.length ? null : el("p", { text: empty })),
    ...items.map(card),
    canPropose ? form() : null);
  const waiting = [...data.reviews, ...data.mappings, ...data.coverage].filter((i) => i.status === "proposed").length;
  const usable = data.editions.filter((e) => e.usable).length;
  main(el("div", { class: "details-layout" },
    el("div", {},
      el("div", { class: "card" },
        el("h2", { text: "Wording by date" }),
        el("p", { class: "muted", text: "Which edition's words answer for each provision on a given day. Kept here for review: nothing on this page is public, and the public date control is off." }),
        el("p", {}, pill(usable ? "ok" : "warn", `${plural(usable, "edition", "editions")} can be relied on`), " ",
          waiting ? pill("warn", `${waiting} waiting for an approver`) : pill("low", "Nothing waiting")),
        !canPropose && !canApprove ? el("p", { class: "muted", text: agent ? "Agent accounts read this page. A person proposes and another approves." : "Proposing needs the reviewer role; approving needs the approver role." }) : null,
        el("nav", { class: "toolbar-line", "aria-label": "Other pages of this work" },
          el("a", { class: "link-button", href: `#/doc/${id}/changes`, text: "Status and changes" }),
          el("a", { class: "link-button", href: `#/doc/${id}/details`, text: "Details" }),
          el("a", { class: "link-button", href: `#/doc/${id}`, text: "Document" })),
        canApprove ? el("p", {}, el("a", { href: "/api/dated/export", text: "Export every approved and withdrawn item, for staging" })) : null),
      section("Dated reviews", "One review answers for one provision over one stretch of days. Two approved reviews never answer for the same day.",
        data.reviews, reviewCard, "No dated review is recorded for this work.", reviewForm),
      section("The same provision across editions", "Mappings join a provision of one edition to the same provision in the next.",
        data.mappings, mappingCard, "No mapping is recorded for this work.", mappingForm),
      section("Coverage of changes", "Whether the changes later laws made to this work were all looked for.",
        data.coverage, coverageCard, "No coverage statement is recorded for this work.", coverageForm)),
    original.panel));
}
