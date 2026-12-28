"use strict";

// Whether two records, or two courts, are one thing (GRF-10): the pairs something suggested or someone
// chose, and one pair side by side with what a finding would touch, what it says and who decides it.
// Uses app.js's helpers (el, api, main, toast, setCrumbs, pill, message, ago, operatorName, viewData) and
// series.js's (seriesField, textInput, reasonForm, statePill). No inline handlers (strict CSP).

const IDENTITY_KIND = { record: "Records", court: "Courts" };
const IDENTITY_STATE = {
  suggested: ["low", "To compare"], proposed: ["warn", "Waiting for an approver"], changed: ["high", "Changed: compare again"],
  checked: ["ok", "Decided"], rejected: ["low", "Finding rejected"], withdrawn: ["low", "Finding withdrawn"], merged: ["ok", "Merged"],
};
const IDENTITY_FACT = {
  name: "Name as printed", language: "Language", script: "Script", place: "Place", class: "Type", number: "Number", date: "Date",
  court: "Court", printed_in: "Printed in", pages: "Pages", source: "Official copy", level: "Level",
  valid_from: "Sat from", valid_until: "Sat until", appeals_to: "Appeals go to",
};
const IDENTITY_FINDING = {
  same: ["The same", "One entry, recorded twice. One ID stays."],
  distinct: ["Different", "Two entries. The likeness is only in the name."],
  related_edition: ["Editions of one work", "A translation, a reprint or a consolidation. Both stay."],
  successor: ["One followed the other", "The later one took the earlier one's place. Both stay."],
  unresolved: ["Not settled", "The evidence does not say. Both stay, and the pair is listed as unsettled."],
};
const AFFECTED = [
  ["citations", "citation of it", "citations of it"], ["citations_made", "citation it makes", "citations it makes"],
  ["changes", "legal change naming it", "legal changes naming it"], ["case_law", "case law finding", "case law findings"],
  ["dated_texts", "dated wording review", "dated wording reviews"], ["statuses", "legal status", "legal statuses"],
  ["publications", "publication in a series", "publications in a series"], ["texts", "language text", "language texts"],
];

const identityHref = (p) => `#/identity/${p.kind}/${encodeURIComponent(p.one)}/${encodeURIComponent(p.other)}`;
const languageName = (code) => { try { return code ? new Intl.DisplayNames(["en"], { type: "language" }).of(code) : null; } catch { return code; } };

async function identityListView() {
  const turn = ++app.turn;
  setCrumbs("Duplicates");
  const first = await viewData("/api/identity");
  if (turn !== app.turn) return;
  const { counts, may, methods } = first.data;
  const total = Object.values(counts).reduce((a, b) => a + b, 0);
  const show = el("select", {}, el("option", { value: "", text: `Everything (${total.toLocaleString()})` }),
    Object.entries(IDENTITY_STATE).filter(([state]) => counts[state]).map(([state, [, text]]) => el("option", { value: state, text: `${text} (${counts[state].toLocaleString()})` })));
  const kind = el("select", {}, el("option", { value: "", text: "Records and courts" }), Object.entries(IDENTITY_KIND).map(([value, text]) => el("option", { value, text })));
  const list = el("ul", { class: "identity-list" });
  const said = el("p", { class: "muted", role: "status" });
  const more = el("p", {});
  let asked = 0, shown = 0;
  const row = (p) => el("li", {},
    el("a", { href: identityHref(p) }, el("bdi", { text: p.names[0] || p.one }), el("span", { class: "muted", text: " and " }), el("bdi", { text: p.names[1] || p.other })),
    " ", statePill(IDENTITY_STATE, p.state), p.finding && p.state !== "suggested" ? pill("low", IDENTITY_FINDING[p.finding][0]) : null,
    el("div", { class: "muted small", text: `${p.kind === "court" ? "Courts" : `Records${p.place ? ` · ${p.place.toUpperCase()}` : ""}`} · ${methods[p.method] || p.method}` }));
  const draw = (data, add) => {
    if (!add) { list.replaceChildren(); shown = 0; }
    list.append(...data.pairs.map(row));
    shown += data.pairs.length;
    said.textContent = data.total ? `${shown.toLocaleString()} of ${data.total.toLocaleString()} shown` : total ? "No pair here. Choose another state above." : "Nothing looks like a duplicate.";
    more.replaceChildren(shown < data.total ? el("button", { type: "button", text: "Show more", on: { click: () => ask(true) } }) : "");
  };
  const ask = async (add = false) => {
    const mine = ++asked;
    const from = add ? shown : 0;
    const found = await api(`/api/identity?state=${show.value}&kind=${kind.value}&offset=${from}`);
    if (mine !== asked || turn !== app.turn) return;
    if (!found.ok) { said.textContent = message(found); return; }
    draw(found.data, add);
    if (add && list.children[from]) list.children[from].querySelector("a").focus();
  };
  show.addEventListener("change", () => ask());
  kind.addEventListener("change", () => ask());
  draw(first.data);
  const of = el("select", {}, el("option", { value: "record", text: "Records" }), el("option", { value: "court", text: "Courts" }));
  const a = textInput("", { required: true, maxlength: "160" }), b = textInput("", { required: true, maxlength: "160" });
  main(
    el("div", { class: "card" },
      el("h2", { text: "Duplicates" }),
      el("p", { class: "muted", text: "Pairs that may be one record, or one court, entered twice. A likeness is only a suggestion: compare the two, then say what they are to each other. An approver decides." }),
      el("div", { class: "editor-grid" }, seriesField("Show", show), seriesField("Of", kind)),
      said, list, more),
    may.propose ? el("details", { class: "card" }, el("summary", { text: "Compare two others" }),
      el("form", { on: { submit: (event) => { event.preventDefault(); location.hash = identityHref({ kind: of.value, one: a.value.trim(), other: b.value.trim() }); } } },
        el("div", { class: "editor-grid" }, seriesField("Of", of), seriesField("First ID", a, "A court is its register and ID, such as ng:ng-fhc."), seriesField("Second ID", b)),
        el("p", { class: "editor-actions" }, el("button", { class: "primary", type: "submit", text: "Compare" })))) : null);
}

function identityFacts(data) {
  const [one, other] = data.entries;
  const value = (entry, key) => {
    const v = entry[key];
    if (!v) return el("span", { class: "muted", text: "Not stated" });
    if (key === "source") return el("a", { href: v, target: "_blank", rel: "noopener noreferrer", text: "Open the official copy" });
    if (key === "language") return languageName(v);
    if (key === "place") return data.places[v] || v;
    if (key === "class" || key === "level") return String(v).replaceAll("_", " ");
    return el("bdi", { text: v });
  };
  const head = (entry) => el("th", { scope: "col" }, data.kind === "record" && !data.missing.includes(entry.id)
    ? el("a", { href: `#/doc/${encodeURIComponent(entry.id)}`, text: entry.id }) : entry.id);
  return el("table", { class: "list identity-facts" },
    el("thead", {}, el("tr", {}, el("td"), head(one), head(other))),
    el("tbody", {}, data.facts.filter((key) => one[key] || other[key]).map((key) => {
      const differs = data.conflicts.includes(key);
      return el("tr", { class: differs ? "differs" : "" },
        el("th", { scope: "row" }, IDENTITY_FACT[key], differs ? [" ", pill("warn", "Differs")] : null),
        el("td", {}, value(one, key)), el("td", {}, value(other, key)));
    })));
}

function identityAffected(data, id) {
  const at = id === data.one ? 0 : 1;
  const counts = data.affected[at];
  if (!counts) return el("p", { text: "This finding is kept here. A court's own entry is changed in its register, by its reviewer." });
  const lines = AFFECTED.filter(([key]) => counts[key]).map(([key, one, many]) => `${counts[key].toLocaleString()} ${counts[key] === 1 ? one : many}`);
  return [
    el("p", {}, el("strong", { text: "If they are merged: " }), `${id} would answer with ${at ? data.one : data.other}.`),
    lines.length ? el("p", {}, `It has ${lines.join(", ")}.`) : null,
    el("p", { class: "muted small", text: "Readers' saved links, monitors and API clients that hold this ID are not counted here: they would be sent to the record that stays. Confirming this changes nothing public. The merge is made when the collection is next prepared, and cannot be taken back after that." }),
  ];
}

function identityForm(data, onSend) {
  const head = data.history[0];
  const choices = data.findings.map((finding) => {
    const [title, what] = IDENTITY_FINDING[finding];
    const barred = finding === "same" && data.impossible;
    return el("label", { class: "role-choice" }, el("input", { type: "radio", name: "finding", value: finding, required: true, disabled: Boolean(barred) }),
      el("span", {}, el("strong", { text: title }), el("span", { class: "muted", text: ` · ${barred ? `${data.impossible}.` : what}` })));
  });
  const first = el("select", {}, el("option", { value: "", text: "Choose…" }), data.entries.map((e) => el("option", { value: e.id, text: `${e.name} (${e.id})` })));
  const firstLabel = el("span", { class: "editor-label" });
  const firstField = el("label", { class: "editor-field" }, firstLabel, first);
  const from = textInput("", { maxlength: "10", placeholder: "2019 or 2019-04-30" }), to = textInput("", { maxlength: "10" });
  const evidence = el("input", { type: "url", placeholder: "https://…" });
  const evidenceField = seriesField("Evidence: the address that shows it", evidence);
  const period = el("div", { class: "editor-grid" }, seriesField("Shown to be the same from", from, "A year, a month or a day."), seriesField("To (optional)", to));
  const reason = el("textarea", { rows: 3, maxlength: "4000", required: true });
  const answers = data.conflicts.length ? el("input", { type: "checkbox", required: true }) : null;
  const touched = el("div", { class: "series-move", "aria-live": "polite" });
  const chosen = () => (form.querySelector("input[name=finding]:checked") || {}).value;
  const draw = () => {
    const finding = chosen();
    const pick = finding === "same" || finding === "successor";
    firstField.hidden = !pick; first.required = pick;
    firstLabel.textContent = finding === "same" ? "Which ID stays?" : "Which came first?";
    period.hidden = finding !== "same"; from.required = evidence.required = finding === "same";
    touched.hidden = finding !== "same" || !first.value;
    if (!touched.hidden) touched.replaceChildren(...[identityAffected(data, first.value === data.one ? data.other : data.one)].flat().filter(Boolean));
  };
  const problem = el("p", { class: "warn", role: "alert", hidden: true });
  const send = el("button", { class: "primary", type: "submit", text: "Propose this finding" });
  const form = el("form", { class: "series-form", on: { change: draw, submit: async (event) => {
    event.preventDefault();
    send.disabled = true; problem.hidden = true;
    const saved = await onSend({
      finding: chosen(), first: first.value || null, period_from: from.value, period_to: to.value, evidence_url: evidence.value.trim(),
      reason: reason.value, conflicts: answers && answers.checked ? data.conflicts : [], facts_sha256: data.facts_sha256,
      expected_revision: head ? head.revision : null,
    });
    send.disabled = false;
    if (saved.ok) return;
    problem.textContent = message(saved); problem.hidden = false;
  } } },
  el("fieldset", { class: "role-choices" }, el("legend", { class: "editor-label", text: "What are they to each other?" }), choices),
  firstField, touched, period, evidenceField,
  seriesField("Reason", reason, "What you compared, and what settles it. It is kept with the finding."),
  answers ? el("label", { class: "role-choice" }, answers, el("span", { text: `My reason answers what differs: ${data.conflicts.map((key) => IDENTITY_FACT[key].toLowerCase()).join(", ")}.` })) : null,
  problem, el("p", { class: "editor-actions" }, send));
  draw();
  return form;
}

function identitySaid(data, revision) {
  const line = (label, value) => value ? el("tr", {}, el("th", { scope: "row", text: label }), el("td", {}, value)) : null;
  const firstLabel = revision.finding === "same" ? "The ID that stays" : "Came first";
  return el("table", { class: "list series-facts" }, el("tbody", {},
    line("Finding", el("strong", { text: IDENTITY_FINDING[revision.finding][0] })),
    line(firstLabel, revision.first),
    line("Period", revision.period_from ? `From ${revision.period_from}${revision.period_to ? ` to ${revision.period_to}` : ""}` : null),
    line("Evidence", revision.evidence_url ? el("a", { href: revision.evidence_url, target: "_blank", rel: "noopener noreferrer", text: revision.evidence_url }) : null),
    line("Reason", revision.reason),
    line("Found by", data.methods[revision.method] || revision.method)));
}

async function identityPairView(kind, a, b) {
  const turn = ++app.turn;
  const query = `a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`;
  const { data } = await viewData(`/api/identity/${encodeURIComponent(kind)}?${query}`);
  if (turn !== app.turn) return;
  const { may, history } = data, head = history[0];
  app.names = { ...(app.names || {}), ...data.names_of };
  setCrumbs(el("a", { href: "#/identity", text: "Duplicates" }), "Compare two");
  const standing = history.find((r) => r.revision === data.in_force);
  const pending = head && !head.decision, mine = pending && head.author === may.email;
  const open = data.state !== "merged" && !data.missing.length;
  const decide = async (decision, reason = "") => {
    const saved = await api(`/api/identity/${kind}/decision?${query}`, { method: "POST", body: { revision: head.revision, decision, reason } });
    if (!saved.ok) return toast(message(saved));
    toast({ checked: "Finding confirmed, in your name", rejected: "Finding rejected", withdrawn: "Finding withdrawn" }[decision]);
    route();
  };
  const slot = el("div");
  const ask = (form) => { slot.replaceChildren(form); form.querySelector("textarea").focus(); };
  const touched = (r) => r.finding === "same" ? el("div", { class: "series-move" }, identityAffected(data, r.first === data.one ? data.other : data.one)) : null;
  const propose = open && may.propose ? identityForm(data, async (body) => {
    const saved = await api(`/api/identity/${kind}?${query}`, { method: "POST", body });
    if (saved.ok) { toast("Finding proposed: an approver decides it"); route(); }
    return saved;
  }) : null;
  main(
    el("div", { class: "card" },
      el("h2", {}, kind === "court" ? "Are these one court? " : "Are these one record? ", statePill(IDENTITY_STATE, data.state)),
      el("p", { class: "muted", text: `Brought here because: ${data.methods[data.method] || data.method}.` }),
      data.state === "merged" ? el("p", { text: "These two are merged: the old ID answers with the record that stayed. A merge cannot be taken back yet." }) : null,
      data.state === "changed" ? el("p", { class: "warn", text: "One of the two has changed since the last finding, so that finding is not in force. Compare them again." }) : null,
      data.missing.length ? el("p", { class: "warn", text: `${data.missing.join(" and ")} is no longer in the collection. It is shown as it was when last compared.` }) : null,
      identityFacts(data)),
    pending ? el("div", { class: "card draft" }, el("h3", { text: "Proposed" }),
      el("p", {}, `Proposed by ${operatorName(head.author)}, ${ago(head.created_at)}. `,
        mine ? "Another account decides it: an approver." : may.decide ? "Compare the two above with the evidence, then decide." : "It waits for an approver."),
      identitySaid(data, head), touched(head),
      may.decide && !mine && open ? el("p", { class: "editor-actions" },
        data.state === "changed" ? null : el("button", { class: "primary", text: "Confirm this finding", on: { click: () => decide("checked") } }),
        el("button", { class: "danger", text: "Reject…", on: { click: () => ask(reasonForm("Reject this finding", "Reject the finding", (reason) => decide("rejected", reason))) } })) : null,
      slot) : null,
    standing ? el("div", { class: "card" }, el("h3", { text: data.state === "changed" ? "Last decided" : "In force" }),
      el("p", { class: "muted small", text: `Confirmed by ${operatorName(standing.decision.decided_by)}, ${ago(standing.decision.decided_at)}.` }),
      identitySaid(data, standing), pending ? null : touched(standing),
      may.decide && !pending && data.state !== "merged" ? el("p", { class: "editor-actions" },
        el("button", { class: "danger", text: "Withdraw…", on: { click: () => ask(reasonForm("Withdraw this finding: the pair goes back to being compared", "Withdraw the finding", (reason) => decide("withdrawn", reason))) } })) : null,
      pending ? null : slot) : null,
    propose ? (history.length && data.state !== "changed" ? el("details", { class: "card" }, el("summary", { text: "Propose another finding" }), propose)
      : el("div", { class: "card" }, el("h3", { text: "Your finding" }), propose)) : null,
    history.length ? el("div", { class: "card" }, el("h3", { text: "History" }), el("ul", { class: "identity-list" }, history.map((r) => el("li", {},
      el("strong", { text: IDENTITY_FINDING[r.finding][0] }), " ", r.decision ? statePill({ checked: ["ok", "Confirmed"], rejected: ["high", "Rejected"], withdrawn: ["high", "Withdrawn"] }, r.decision.decision) : pill("warn", "Waiting"),
      el("div", { class: "muted small", text: `${operatorName(r.author)}, ${ago(r.created_at)}${r.decision ? ` · decided by ${operatorName(r.decision.decided_by)}, ${ago(r.decision.decided_at)}` : ""}` }),
      el("p", { text: r.reason }), r.decision && r.decision.reason ? el("p", {}, el("strong", { text: "Decision: " }), r.decision.reason) : null)))) : null);
}

async function identityView(parts) {
  return parts.length >= 3 ? identityPairView(parts[0], parts[1], parts[2]) : identityListView();
}
