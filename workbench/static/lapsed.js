"use strict";

// Conclusions that no longer stand as they were approved (GRF-11): what moved under each, who looks at it
// again and by when. Readers already are not told most of them. Uses app.js's helpers and series.js's (seriesField). No inline handlers (strict CSP).

const LAPSED_KIND = {
  propositions: ["What a judgment decided", "propositions"], findings: ["How a judgment treats another", "findings"],
  identity: ["Whether two entries are one"], links: ["Link between two records", "changes"],
  review: ["Wording by date", "dated"], mapping: ["The same provision across editions", "dated"],
  coverage: ["Whether every change was looked for", "dated"],
};
const lapsedHref = (i) => i.kind === "identity" ? identityHref({ kind: i.pair[0], one: i.pair[1], other: i.pair[2] })
  : `#/doc/${encodeURIComponent(i.document)}/${LAPSED_KIND[i.kind][1]}`;
const lapsedTitle = (i) => i.kind === "identity" ? `${i.pair[1]} and ${i.pair[2]}` : i.kind === "links" ? `${i.title || i.work} and ${i.target}` : i.title || i.work;

// A line above the work queue, only while something waits.
function lapsedNotice() {
  const box = el("div");
  api("/api/lapsed").then((result) => {
    if (!result.ok || !result.data.items.length) return;
    const items = result.data.items, late = items.filter((i) => i.overdue).length, free = items.filter((i) => !i.reviewer).length;
    box.append(el("div", { class: "card" }, el("h3", { text: "Conclusions to look at again" }),
      el("p", {}, `${items.length.toLocaleString()} no longer ${items.length === 1 ? "stands" : "stand"} as approved. `,
        late ? [pill("high", `${late} overdue`), " "] : null, free ? pill("warn", `${free} not given to anyone`) : null),
      el("p", {}, el("a", { href: "#/lapsed", text: "Open the list" }))));
  }).catch(() => {});
  return box;
}

async function lapsedView() {
  const turn = ++app.turn;
  setCrumbs(el("a", { href: "#/queue", text: "Work queue" }), "To look at again");
  const { data } = await viewData("/api/lapsed");
  if (turn !== app.turn) return;
  const { may } = data;
  app.names = { ...(app.names || {}), ...data.names_of };
  const row = (i) => {
    const slot = el("div");
    const send = async (body, said) => {
      const saved = await api(`/api/lapsed/${i.dependency}`, { method: "POST", body: { ...body, steps: i.steps } });
      if (!saved.ok) return toast(message(saved));
      toast(said);
      route();
    };
    const open = (form) => { slot.replaceChildren(form); form.querySelector("select, textarea").focus(); };
    const cancel = () => el("button", { type: "button", text: "Cancel", on: { click: () => slot.replaceChildren() } });
    const noteForm = (label, action, step, said) => {
      const note = el("textarea", { rows: 3, maxlength: "2000", required: true });
      open(el("form", { class: "series-reason", on: { submit: async (event) => {
        event.preventDefault();
        await send({ action: step, note: note.value }, said);
      } } }, seriesField(label, note), el("p", { class: "editor-actions" }, el("button", { class: "primary", type: "submit", text: action }), cancel())));
    };
    const give = () => {
      const who = el("select", { required: true }, data.reviewers.map((p) => el("option", { value: p.email, text: p.name })));
      who.value = i.reviewer || may.email;
      const due = el("input", { type: "date", required: true, min: today(), value: i.due && !i.overdue ? i.due : "" });
      open(el("form", { class: "series-move", on: { submit: async (event) => {
        event.preventDefault();
        await send({ action: "assigned", reviewer: who.value, due: due.value }, "Given, with its day");
      } } }, el("div", { class: "editor-grid" }, seriesField("Reviewer", who), seriesField("Due", due)),
      el("p", { class: "editor-actions" }, el("button", { class: "primary", type: "submit", text: "Save" }), cancel())));
    };
    return el("li", {},
      el("a", { href: lapsedHref(i) }, el("bdi", { text: lapsedTitle(i) })), " ",
      i.overdue ? pill("high", "Overdue") : i.reviewer ? null : pill("warn", "Not given to anyone"),
      el("div", { class: "muted small", text: LAPSED_KIND[i.kind][0] }),
      el("p", { text: i.why }),
      i.reviewer ? el("p", {}, `With ${operatorName(i.reviewer)}, due ${i.due}.`) : null,
      i.tried ? el("p", {}, el("strong", { text: "Last attempt: " }), i.tried.note, el("span", { class: "muted small", text: ` ${operatorName(i.tried.author)}, ${ago(i.tried.created_at)}` })) : null,
      may.act ? el("p", { class: "editor-actions" },
        el("a", { class: "link-button", href: lapsedHref(i), text: "Review it again" }),
        el("button", { text: i.reviewer ? "Change reviewer or day…" : "Give to a reviewer…", on: { click: give } }),
        el("button", { text: "Note an attempt…", on: { click: () => noteForm("What was tried, and what is in the way?", "Save the note", "tried", "Noted") } }),
        i.kind === "links" && may.settle ? el("button", { text: "The link still holds…", on: { click: () => noteForm("What shows that the link still holds?", "Confirm the link", "settled", "Link confirmed, in your name") } }) : null) : null,
      slot);
  };
  main(
    el("div", { class: "card" }, el("h2", { text: "To look at again" }),
      el("p", { class: "muted", text: "Each was approved, and something it rests on has changed since. Readers are not told these conclusions until they are reviewed again. A link between two records and a dated review are the exceptions: each stays in use while you check it." }),
      data.items.length ? el("ul", { class: "identity-list" }, data.items.map(row)) : el("p", { text: "Every approved conclusion stands as it was approved." })),
    data.settled.length ? el("div", { class: "card" }, el("h3", { text: "Lately settled" }), el("ul", { class: "identity-list" }, data.settled.map((s) => el("li", {},
      el("bdi", { text: lapsedTitle(s.what) }), el("div", { class: "muted small", text: `${LAPSED_KIND[s.what.kind][0]} · ${s.by_hand ? `confirmed by ${operatorName(s.author)}` : "reviewed again, or its basis changed again"}` }),
      s.by_hand ? el("p", { text: s.note }) : null)))) : null);
}
