"use strict";

// The Reader reports section: what readers of the public website pointed at on a record, for reviewers and
// admins to check against the official copy and close (workbench/reader_reports.py). el, api, main, pill,
// setCrumbs, toast, day and message are in app.js; trafficCountry is in traffic.js. No inline handlers.

const DESCRIBES = {
  legal_aid: "Legal aid or advice organisation",
  lawyer: "Lawyer or law firm",
  business: "Business",
  government: "Government, parliament or court",
  journalist_civil_society: "Journalist or civil society",
  researcher: "Researcher or academic",
  student: "Student",
  developer: "Developer building a product or tool",
  other: "Other",
  prefer_not_to_say: "Prefer not to say",
  not_said: "Not said",
};
const CLOSE_AS = [
  ["fixed", "Fixed"],
  ["nothing_wrong", "Nothing wrong"],
  ["spam", "Spam"],
];

const describesLabel = (value) => DESCRIBES[value || "not_said"] || value;
const worksInLabel = (value) =>
  !value || value === "not_said" ? "Not said" : value === "prefer_not_to_say" ? "Prefer not to say" : trafficCountry(value);
const networks = (n) => `${n} ${n === 1 ? "network" : "networks"}`;

// Where a spot is, in words: the words quoted, the part, or the whole record.
function reportedWhere(spot) {
  if (spot.scope === "record") return el("span", { class: "muted", text: "Whole record" });
  const part = spot.anchor
    ? spot.anchor.replace(/-/g, " ").replace(/^./, (c) => c.toUpperCase())
    : spot.quote ? "" : "Somewhere in the text";
  return el("span", {}, part ? el("span", { class: "muted", text: part }) : "",
    spot.quote ? el("span", { class: "reported-quote", text: `${part ? " " : ""}“${spot.quote}”` }) : "");
}

async function readerReportsView() {
  const turn = ++app.turn;
  setCrumbs("Reader reports");
  const result = await api("/api/reader-reports");
  if (turn !== app.turn) return;
  if (!result.ok) return main(el("div", { class: "card" }, el("p", { text: message(result) })));
  const { records, more } = result.data;
  main(
    el("div", { class: "card" },
      el("h2", { text: "Reader reports" }),
      el("p", { class: "muted", text: "What readers of the public website pointed at. Check each against the official copy; nothing public changes because of a report, and a fix goes back through approval." }),
      records.length
        ? el("table", { class: "list reader-reports" },
            el("thead", {}, el("tr", {}, ["Record", "Where and why", "Networks", "Last"].map((name) => el("th", { text: name })))),
            el("tbody", {}, records.map((record) => el("tr", {},
              el("td", {}, el("a", { href: `#/reports/${encodeURIComponent(record.source_id)}`, text: record.title }),
                el("div", { class: "muted small", text: record.source_id })),
              el("td", {}, record.spots.slice(0, 3).map((spot) => el("div", {},
                reportedWhere(spot), " ", el("span", { class: "muted small", text: `${spot.reason_label} ×${spot.reports}` }))),
                record.spots.length > 3 ? el("div", { class: "muted small", text: `and ${record.spots.length - 3} more` }) : "",
                record.burst ? pill("warn", "Burst: one network reached its limit") : ""),
              el("td", { text: String(record.networks) }),
              el("td", { text: day(record.last) })))))
        : el("p", { class: "muted", text: "No open reports." }),
      more ? el("p", { class: "muted small", text: `${more} more records have open reports; close some to see them.` }) : ""));
}

async function readerReportView(sourceId) {
  const turn = ++app.turn;
  const result = await api(`/api/reader-reports/${encodeURIComponent(sourceId)}`);
  if (turn !== app.turn) return;
  setCrumbs(el("a", { href: "#/reports", text: "Reader reports" }), result.ok ? result.data.title : sourceId);
  if (!result.ok) return main(el("div", { class: "card" }, el("p", { text: message(result) }), el("p", {}, el("a", { href: "#/reports", text: "Back to the reports" }))));
  const record = result.data;
  const close = async (spot, state, buttons, text) => {
    const open = buttons.filter((b) => !b.disabled);
    open.forEach((b) => { b.disabled = true; });
    const done = await api("/api/reader-reports/close", { method: "POST", body: { ids: spot.ids, state, ...(state === "fixed" ? { ...text, offered: (spot.destination.choices || []).map((one) => [one.text, one.approval]) } : {}) } });
    if (!done.ok) {
      open.forEach((b) => { b.disabled = false; });
      toast(message(done));
      if (done.status === 409) readerReportView(sourceId); // what readers have is another than was shown
      return;
    }
    toast(state === "spam" ? "Dismissed as spam." : "Closed.");
    readerReportView(sourceId);
  };
  main(el("div", { class: "card" },
    el("h2", { text: record.title }),
    el("p", { class: "muted", text: `${networks(record.networks)} · ${record.reports} ${record.reports === 1 ? "report" : "reports"} open · last ${day(record.last)}` }),
    record.burst ? el("p", {}, pill("warn", "Burst: one network reached its limit on this record")) : "",
    record.documents.length
      ? el("p", {}, el("a", { class: "link-button", href: `#/doc/${encodeURIComponent(record.documents[0])}/details`, text: "Open Details" }))
      : el("p", { class: "muted", text: "No review document is published as this record." }),
    record.spots.map((spot) => {
      const buttons = [];
      const where = spot.where || {};
      const choices = spot.destination.choices || [];
      const heading = `fix-${spot.ids[0]}`;
      // The very text and approval shown here are what it closes on: the server refuses any other.
      const named = (one) => ({ text: one.text, approval: one.approval });
      let chosen = spot.destination.verified ? named(spot.destination) : null;
      const open = where.document
        ? el("a", { class: "link-button", href: `#/doc/${encodeURIComponent(where.document)}${where.page ? `/page/${where.page}?reported=${encodeURIComponent(spot.quote || "")}` : ""}`,
            text: where.page ? `Open page ${where.page} at these words` : "Open the document" })
        : "";
      return el("div", { class: "reported-spot" },
        el("div", { class: "reported-head" }, reportedWhere(spot), el("span", { class: "muted small", text: networks(spot.networks) })),
        el("div", { class: "muted small" }, spot.reason_label, spot.language ? ` · ${spot.language.toUpperCase()}` : ""),
        where.found === false ? el("p", {}, pill("ok", "No longer in the reviewed text: likely fixed already")) : "",
        spot.changed_by.length ? el("p", { class: "small" }, "Law that changed it, as the reader chose: ", spot.changed_by.join(", ")) : "",
        // "Fixed" is about what readers have: it waits until the approved correction is public.
        el("p", { class: "small", id: heading }, spot.destination.verified ? pill("ok", "Correction public") : choices.length ? pill("medium", "Your choice") : pill("medium", "Not public yet"), " ", spot.destination.words, " ",
          spot.destination.href ? el("a", { href: spot.destination.href, target: "_blank", rel: "noopener", text: "See it as readers do ↗" }) : ""),
        choices.length ? el("fieldset", { class: "reported-choices", "aria-describedby": heading },
          el("legend", { class: "small", text: "Which text has the correction?" }),
          choices.map((one) => el("div", {},
            el("label", {}, el("input", { type: "radio", name: heading, value: one.text, on: { change: () => { chosen = named(one); buttons[0].disabled = false; } } }), " ",
              one.language ? `${one.language.toUpperCase()} text, approval ${one.approval}` : `${one.words}, approval ${one.approval}`), " ",
            one.href ? el("a", { class: "small", href: one.href, target: "_blank", rel: "noopener", text: "See it as readers do ↗" }) : ""))) : "",
        el("div", { class: "reported-actions" }, open, ...CLOSE_AS.map(([state, label]) => {
          const waits = state === "fixed" && !spot.destination.verified;
          const button = el("button", { class: state === "spam" ? "muted" : "", text: label, disabled: waits, "aria-describedby": waits ? heading : null, on: { click: () => close(spot, state, buttons, chosen) } });
          buttons.push(button);
          return button;
        })));
    }),
    el("p", { class: "muted small", text: "Closing a spot clears its reports; new ones start a fresh count. A fix goes back through approval before it is republished, and a spot closes as fixed once readers have it." })));
}

// On a page opened from a report: the words the reader pointed at, above the page.
function showReportedWords() {
  const quote = parseHash(location.hash).query.get("reported");
  if (!quote) return;
  const shown = document.querySelector("#main");
  if (!shown || shown.querySelector(".reported-banner")) return;
  shown.prepend(el("div", { class: "card reported-banner", role: "note" },
    el("strong", { text: "A reader reported these words: " }), el("span", { class: "reported-quote", text: `“${quote}”` })));
}

// The number of open reports on each review document, for the Documents list's badge.
// Asked again at most once a minute: the list is searched as the reviewer types.
let readerCounts = { at: 0, documents: {} };
async function readerReportCounts() {
  if (!app.me || !app.me.reader_reports) return {};
  if (Date.now() - readerCounts.at < 60_000) return readerCounts.documents;
  const result = await api("/api/reader-reports/counts");
  readerCounts = { at: Date.now(), documents: result.ok ? result.data.documents : {} };
  return readerCounts.documents;
}
