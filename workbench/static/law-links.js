"use strict";

// The changes one later Act makes, entered together, and the laws those changes wait for (owner, 2027-01-01):
// an amending Act often changes words an earlier Act put into a main law, and the main law may not be here
// yet. Each change says which law it is made to, by record or by name as cited, and which section of this
// Act put the words in. Uses app.js's helpers. No inline handlers (strict CSP).

const CHANGE_LABEL = { substituted: "Replaced", inserted: "Inserted", words_amended: "Words amended", repealed: "Repealed", renumbered: "Renumbered" };
const changeLabel = (effect) => CHANGE_LABEL[effect] || spaced(effect || "");

// A provision as a reader cites it ("s. 5", "s. 5(2)", "Article 3"), from a document's list of provisions.
function citeProvisions(provisions) {
  const held = Object.fromEntries(provisions.map((p) => [p.locator, p]));
  const cite = (locator) => {
    const p = held[locator];
    if (!p) return locator;
    const [top, ...rest] = String(locator).split("__");
    const first = ((held[top] || {}).label || "").replace(/\.$/, "");
    const name = /^\d/.test(first) ? `s. ${first}` : first;
    return !rest.length ? name || locator : name && p.label ? `${name}${p.label}` : locator;
  };
  // Cited name -> locator, only where one provision has that name.
  const byName = {}, twice = new Set();
  for (const p of provisions) {
    const name = cite(p.locator).toLowerCase();
    if (byName[name]) twice.add(name);
    byName[name] = p.locator;
  }
  for (const name of twice) delete byName[name];
  return { cite, held, find: (text) => held[text] ? text : byName[text.trim().toLowerCase()] || null };
}

// "2019 Act" from a title, as a person says it; "law" where the title names no Act.
function shortLaw(title) {
  const year = (String(title || "").match(/\b(1[89]|20)\d\d\b/g) || []).pop();
  return [year, /\bact\b/i.test(title || "") ? "Act" : "law"].filter(Boolean).join(" ");
}

// Pasted change rows, one per line, columns split by tabs (from a spreadsheet) or by " | ": change, section
// changed, its section, its locator, the words that say so, note, amending words, the section of this Act
// that put the words in. An inserted provision's column reads "s. 41A after sec_41". A first line naming the
// columns is skipped. Nothing is added unless every line reads: the errors name each line that doesn't.
function readPastedRows(text, effects, places, own) {
  const effectOf = (cell) => {
    const wanted = cell.trim().toLowerCase().replace(/\s+/g, "_");
    return effects.find((x) => x === wanted) || Object.keys(CHANGE_LABEL).find((x) => spaced(CHANGE_LABEL[x]).toLowerCase().replace(/\s+/g, "_") === wanted) || null;
  };
  const known = (x) => !own || places.find(x);
  const rows = [], errors = [];
  text.split(/\r?\n/).forEach((raw, index) => {
    if (!raw.trim()) return;
    const cells = (raw.includes("\t") ? raw.split("\t") : raw.split(" | ")).map((c) => c.trim());
    if (index === 0 && cells[0].toLowerCase() === "change") return;
    const line = `Line ${index + 1}`;
    const effect = effectOf(cells[0] || "");
    if (!effect) return errors.push(`${line}: "${cells[0]}" is not a change (${effects.map(changeLabel).join(", ")})`);
    const [, place = "", section = "", sectionAt = "", quote = "", note = "", words = "", putIn = ""] = cells;
    if (!place) return errors.push(`${line}: no section changed`);
    if (cells.length > 8) return errors.push(`${line}: ${cells.length} columns, at most 8`);
    const row = { effect, section, sectionAt, quote, note, words };
    if (putIn && !own) {
      const none = putIn.toLowerCase() === "none";
      if (!none && !places.find(putIn)) return errors.push(`${line}: "${putIn}" is not a section of this Act`);
      row.putIn = none ? "none" : places.find(putIn);
    }
    if (effect === "inserted") {
      const split = place.match(/^(.*?)\s+after\s+(.+)$/i);
      if (!split) return errors.push(`${line}: an inserted provision reads "s. 41A after s. 41"`);
      if (!known(split[2])) return errors.push(`${line}: "${split[2]}" is not a provision of this law`);
      row.names = split[1];
      row.where = split[2];
    } else {
      const unknown = place.toLowerCase() === "whole" ? [] : place.split(",").map((x) => x.trim()).filter((x) => x && !known(x));
      if (unknown.length) return errors.push(`${line}: ${unknown.map((x) => `"${x}"`).join(", ")} not a provision of this law`);
      row.where = place;
    }
    rows.push(row);
  });
  return { rows, errors };
}

// A box that finds a document by its title: what is typed stays a name until one of the titles is chosen.
function documentFinder(label, onPick) {
  const list = el("datalist", { id: `finder-${++fieldCount}` });
  const input = el("input", { type: "text", list: list.id, autocomplete: "off", "aria-label": label });
  let asked = 0, timer = null, picked = null;
  const offered = new Map();
  input.addEventListener("input", () => {
    picked = offered.get(input.value.trim()) || null;
    onPick(picked);
    clearTimeout(timer);
    if (picked || input.value.trim().length < 3) return;
    timer = setTimeout(async () => {
      const turn = ++asked;
      const found = await api(`/api/documents?${new URLSearchParams({ q: input.value.trim(), limit: "12" })}`);
      if (turn !== asked || !found.ok) return;
      offered.clear();
      for (const d of found.data.documents) offered.set(`${d.title} · ${d.id}`, d);
      list.replaceChildren(...[...offered.keys()].map((value) => el("option", { value })));
    }, 250);
  });
  return { box: el("span", {}, input, list), input, picked: () => picked,
    choose: (d) => { const value = `${d.title} · ${d.id}`; offered.set(value, d); input.value = value; picked = d; onPick(d); } };
}

// The changes one later Act makes, entered together: the Act, the date and the law changed once, then a
// fieldset per change. Every one is checked by the server before any is saved.
function batchForm(data, id, title, done) {
  const places = citeProvisions(data.provisions);
  const thisLaw = `this ${shortLaw(title)}`;
  const name = el("input", { type: "text", placeholder: "Finance Act, 2024" });
  const from = el("input", { type: "date" });
  const url = el("input", { type: "url", placeholder: "https://…" });
  const lawId = el("input", { type: "text", placeholder: "ng-finance-act-2024" });
  const precision = el("select", {}, data.precisions.map((p) => el("option", { value: p, text: p })));
  precision.value = "day";
  const conditions = el("textarea", { rows: 1, placeholder: "“on a date the Minister appoints”" });
  const inText = el("select", {}, data.in_this_text.map((x) => el("option", { value: x, text: IN_TEXT_LABEL[x] || x })));
  inText.value = "unknown";
  // The same answer for the law's other language versions (pilot, 2026-12-09): off unless asked for, since
  // one version may show a change another does not. Each answer is still kept against its own text.
  const others = data.other_versions || [];
  const allVersions = el("input", { type: "checkbox" });

  // The later Act's own sections, when the workbench holds it: each change may name the one that makes it, so
  // assistants can be sent to the new words (legal-status plan, Phase 2B).
  const laterList = el("datalist", { id: "amending-provisions" });
  let laterFor = "";
  lawId.addEventListener("change", async () => {
    const wanted = lawId.value.trim();
    if (wanted === laterFor) return;
    laterFor = wanted;
    laterList.replaceChildren();
    if (!wanted) return;
    // A work's id names no document of its own when it has several language versions
    // (rw-law-001-2024 → rw-law-001-2024-en): one of its documents, in this text's language if it has one;
    // else the id is a document's own.
    const listing = await api(`/api/documents?q=${encodeURIComponent(wanted)}&limit=20`);
    const docs = listing.ok ? listing.data.documents.filter((d) => d.id === wanted || d.id.startsWith(`${wanted}-`)) : [];
    const here = (data.text_language || "").toLowerCase();
    const pick = docs.find((d) => d.id === wanted) || docs.find((d) => (d.language || "") === here) || docs[0];
    if (!pick) return;
    const found = await api(`/api/documents/${encodeURIComponent(pick.id)}/events`);
    if (!found.ok || lawId.value.trim() !== wanted) return;
    laterList.replaceChildren(...found.data.provisions.map((p) => el("option", { value: p.locator, text: [p.label, p.heading].filter(Boolean).join(" ") })));
  });

  // 2. Which law the changes are made to.
  const finder = documentFinder("The other law: choose it, or type its name", () => settle());
  const targets = [
    ...(data.amends || []).map((law) => ({ ...law, label: (data.amends.length === 1 ? "The main law" : "A law") + " this Act amends" })),
    { own: true, label: thisLaw.replace(/^t/, "T") + " itself" },
    { other: true, label: "Another law" },
  ];
  const group = `target-${++fieldCount}`;
  const radios = targets.map((t) => el("input", { type: "radio", name: group, value: t.own ? "this" : t.other ? "other" : "main", on: { change: () => settle() } }));
  radios[0].checked = true;
  const target = () => targets[radios.findIndex((r) => r.checked)];
  const own = () => Boolean(target().own);
  const targetName = () => { const t = target(); return t.own ? title : t.other ? (finder.picked() || {}).title || finder.input.value.trim() : t.name; };
  const targetHeld = () => { const t = target(); return t.own || (t.other ? Boolean(finder.picked()) : Boolean(t.held)); };
  const choices = el("div", { class: "target-choices", role: "radiogroup", "aria-label": "Which law does it amend?" }, targets.map((t, i) => {
    const line = el("label", { class: "target-choice" }, radios[i],
      el("span", {}, t.label, t.own ? null : el("span", { class: "muted small", text: t.other ? "Choose it, or type its name" : t.name })),
      t.own || t.other || t.held ? null : pill("warn", "Not in the workbench"));
    return line;
  }));
  const otherBox = el("div", { class: "editor-field", hidden: true }, el("span", { class: "editor-label", text: "Its name" }), finder.box,
    el("span", { class: "muted small", text: "Choose a title from the list. If the law is not listed, type its name exactly as the later Act prints it." }));
  const askBox = el("div", {}, field(`Does the text of ${thisLaw} already include these changes?`, inText),
    others.length ? el("label", { class: "muted small" }, allVersions, ` Give this answer for the other language version${others.length === 1 ? "" : "s"} too (${others.join(", ")})`) : null);
  const askLater = el("p", { class: "muted small" });

  // 3. The changes.
  const rowsBox = el("div", { class: "change-rows" });
  const rows = [];
  const placesList = el("datalist", { id: "changes-provisions" }, data.provisions.map((p) => {
    const cited = places.cite(p.locator);
    return el("option", { value: places.find(cited) ? cited : p.locator, text: p.heading || p.label || "" });
  }));
  const putInChoices = () => [el("option", { value: "", text: "Choose the section" }), el("option", { value: "none", text: "None: they are older" }),
    ...data.provisions.map((p) => el("option", { value: p.locator, text: [places.cite(p.locator), p.heading].filter(Boolean).join(" · ").slice(0, 80) }))];
  const number = () => rows.forEach((r, i) => { r.legend.textContent = `Change ${i + 1}`; r.remove.setAttribute("aria-label", `Remove change ${i + 1}`); });
  const addRow = (given = {}) => {
    const input = (placeholder, value = "", list = null) => el("input", { type: "text", placeholder, value, ...(list ? { list } : {}) });
    const row = {
      effect: el("select", {}, data.effects.map((x) => el("option", { value: x, text: changeLabel(x) }))),
      where: input("s. 38", given.where), names: input("s. 39A(2a)", given.names),
      section: input("s. 7", given.section), sectionAt: input("sec_7", given.sectionAt, "amending-provisions"),
      putIn: el("select", { on: { change: () => settle() } }, putInChoices()),
      quote: input("not published", given.quote), note: input("", given.note),
      words: el("textarea", { rows: 6, class: "batch-words", value: given.words || "", placeholder: "Copied exactly from the later Act" }),
      legend: el("legend", {}), remove: el("button", { class: "small", type: "button", text: "Remove" }),
    };
    if (given.effect) row.effect.value = given.effect;
    row.putIn.value = given.putIn || "";
    const whereLabel = el("span", { class: "editor-label" });
    row.where.id = `field-${++fieldCount}`;
    const where = el("div", { class: "editor-field" }, el("label", { for: row.where.id }, whereLabel), row.where);
    const names = field("New section", row.names);
    row.putInField = field(`Section of ${thisLaw} that put those words in`, row.putIn);
    row.draw = () => {
      const inserting = row.effect.value === "inserted";
      names.hidden = !inserting;
      whereLabel.textContent = inserting ? "Put in after, or under" : "Section changed";
      row.putInField.hidden = own();
      if (own()) row.where.setAttribute("list", "changes-provisions"); else row.where.removeAttribute("list");
    };
    row.effect.addEventListener("change", row.draw);
    row.sectionField = field("Section of the later Act", row.section);
    row.box = el("fieldset", { class: "change-row" }, row.legend,
      el("div", { class: "editor-grid" }, names, where, field("Change", row.effect), row.sectionField, row.putInField),
      el("details", { class: "form-more" }, el("summary", { text: "Read or edit the amending words" }), field("Amending words", row.words, "published with the change, and read by Ask")),
      el("details", { class: "form-more" }, el("summary", { text: "More about this change" }),
        el("div", { class: "editor-grid" }, field("That section's locator, if the later Act is held", row.sectionAt), field("The words that say so", row.quote), field("Note", row.note))),
      row.remove);
    row.remove.addEventListener("click", () => { rows.splice(rows.indexOf(row), 1); row.box.remove(); settle(); more.focus(); });
    rows.push(row);
    rowsBox.append(row.box);
    row.draw();
    return row;
  };

  const outcome = el("div", { class: "where-shown", "aria-live": "polite" });
  const send = el("button", { class: "primary", type: "button" });
  const more = el("button", { type: "button", text: "+ Another change", on: { click: () => { addRow().where.focus(); settle(); } } });
  const settle = () => {
    const t = target(), held = targetHeld();
    choices.querySelectorAll(".target-choice").forEach((line, i) => line.classList.toggle("on", radios[i].checked));
    otherBox.hidden = !t.other;
    askBox.hidden = !t.own;
    askLater.hidden = t.own;
    askLater.textContent = held ? "Whether that law's text already includes these changes is answered on that law's own page."
      : `Whether ${t.other ? "that" : "the main"} law's text already includes these changes is asked when that law is added.`;
    rows.forEach((r) => r.draw());
    number();
    const here = t.own || rows.some((r) => r.putIn.value && r.putIn.value !== "none");
    const line = (law, tone, when) => el("div", { class: "where-line" }, el("span", { text: law }), pill(tone, when));
    const later = shortLaw(name.value);
    for (const r of rows) r.sectionField.querySelector("label").textContent = `Section of the ${/\d/.test(later) ? later : "later Act"}`;
    outcome.replaceChildren(line(thisLaw.replace(/^t/, "T"), here ? "ok" : "medium", here ? "After approval" : "Not shown: choose the section that put the words in"),
      ...(t.own ? [] : [line(targetName() || "The law you name", held ? "ok" : "warn", held ? "After approval, once that law is public" : "When the law is added")]));
    send.textContent = `Propose ${plural(rows.length, "change", "changes")}`;
    send.disabled = !rows.length;
  };
  name.addEventListener("input", settle);

  const refuse = (text, box) => { toast(text); const folded = box.closest("details"); if (folded) folded.open = true; box.focus(); };
  send.addEventListener("click", async () => {
    if (!name.value.trim() && !lawId.value.trim()) return refuse("Name the later Act", name);
    if (!url.value.trim()) return refuse("Give the address of the later Act's text: each change is checked against it", url);
    if (!own() && !targetName()) return refuse("Name the law these changes are made to", finder.input);
    const made = [];
    for (const [i, r] of rows.entries()) {
      const where = r.where.value.trim(), inserting = r.effect.value === "inserted", whole = !inserting && where.toLowerCase() === "whole";
      if (!where) return refuse(`Change ${i + 1}: say which section`, r.where);
      if (inserting && !r.names.value.trim()) return refuse(`Change ${i + 1}: name the new section`, r.names);
      if (!own() && !r.putIn.value) return refuse(`Change ${i + 1}: choose the section of ${thisLaw} that put those words in, or “None: they are older”`, r.putIn);
      const named = where.split(",").map((x) => x.trim()).filter(Boolean);
      const at = own() ? named.map((x) => places.find(x)) : [];
      const found = own() && at.every(Boolean);
      if (!whole && !found && named.length > 1) return refuse(`Change ${i + 1}: one section for each change, or sections as the list gives them`, r.where);
      const put = !own() && r.putIn.value !== "none" ? { work: data.work, locator: r.putIn.value, provision: places.cite(r.putIn.value) } : null;
      made.push({
        effect: r.effect.value, whole, provisions: whole || inserting || !found ? [] : at,
        provision: whole || found ? null : where,
        inserted: inserting ? r.names.value.split(",").map((x) => x.trim()).filter(Boolean) : [], insert_after: inserting && found ? at[0] : null,
        asserting_provision: optional(r.section.value.trim()), evidence_locator: optional(r.sectionAt.value.trim()),
        quote: optional(r.quote.value.trim()), note: optional(r.note.value.trim()), amending_words: optional(r.words.value.trim()), put_in_by: put,
      });
    }
    const t = target(), picked = t.other ? finder.picked() : null;
    const body = {
      amending: { work: optional(lawId.value.trim()), citation: optional(name.value.trim()) },
      target: t.own ? null : t.other ? (picked ? { work: picked.id } : { citation: targetName() }) : t.held ? { work: t.work } : { citation: t.name },
      date_from: optional(from.value), precision: from.value ? precision.value : "unknown", conditions: optional(conditions.value.trim()),
      evidence: { url: optional(url.value.trim()) }, in_this_text: own() ? inText.value : null,
      in_this_text_all_versions: own() && allVersions.checked, rows: made,
    };
    send.disabled = true;
    const result = await api(`/api/documents/${id}/changes/batch`, { method: "POST", body });
    send.disabled = false;
    if (!result.ok) return toast(message(result));
    toast(`${plural(result.data.added.length, "change", "changes")} proposed`);
    done();
  });

  // Many at once: pasted, read, and added as ordinary changes to check on screen before proposing.
  const pasted = el("textarea", { rows: 4, "aria-label": "Rows to add", placeholder: "words amended\ts. 5(2)\ts. 3\tsec_3\t\"bank\" for \"institution\"\nrepealed\ts. 9\ts. 4\ninserted\ts. 41A after s. 41\ts. 6" });
  const paste = el("details", { class: "batch-paste" }, el("summary", { text: "Paste rows" }),
    el("p", { class: "muted small", text: "One change per line; columns separated by tabs (from a spreadsheet) or \" | \": change, section changed, the later Act's section, its locator, the words that say so, note, amending words, the section of this Act that put the words in (or “none”). A new section: \"s. 41A after s. 41\". They are added below: check each one there before proposing." }),
    pasted,
    el("p", { class: "editor-actions" }, el("button", { type: "button", text: "Add these rows", on: { click: () => {
      const { rows: read, errors } = readPastedRows(pasted.value, data.effects, places, own());
      if (errors.length) return toast(errors.slice(0, 3).join("; ") + (errors.length > 3 ? `; and ${errors.length - 3} more` : ""));
      if (!read.length) return toast("Nothing to add");
      const blank = rows.length === 1 && !["where", "names", "section", "sectionAt", "quote", "note", "words"].some((k) => rows[0][k].value.trim());
      if (blank) { rows.length = 0; rowsBox.replaceChildren(); }
      read.forEach((r) => addRow(r));
      settle();
      pasted.value = "";
      toast(`${plural(read.length, "row", "rows")} added: check them before proposing`);
    } } })));
  addRow();
  settle();
  return el("div", { class: "card later-act" },
    el("h3", { text: "Add the changes one later Act makes" }),
    placesList, laterList,
    el("h4", { text: "1. The later Act" }),
    field("Name", name),
    el("div", { class: "editor-grid" }, field("In force from", from), field("Address of its text", url)),
    el("details", { class: "form-more" }, el("summary", { text: "More about the later Act" }),
      el("div", { class: "editor-grid" }, field("Its record id, if the workbench holds it", lawId), field("Precision of the date", precision)),
      field("A condition, when no date is known", conditions)),
    el("h4", { text: "2. Which law does it amend?" }),
    choices, otherBox, askBox, askLater,
    el("h4", { text: "3. The changes" }),
    // There is no "superseded" change (owner pilot, 2026-12-09): whatever ends the whole law is one
    // "repealed" row on "whole", and the status panel says whether the law is Repealed or Superseded.
    el("p", { class: "muted small", text: "A later Act that ends the whole law (repeals it, replaces it, or says it ceases to have effect) is one change: “Repealed”, with “whole” as the section. Whether the law is Repealed or Superseded is said under “Is it in force?”." }),
    rowsBox,
    el("p", { class: "editor-actions" }, more), paste,
    el("h4", { text: "Where readers will see these changes" }),
    outcome,
    el("p", { class: "editor-actions end" }, send));
}

// ---- Waiting for the main law ------------------------------------------------------------------------

const lawName = (law) => law.name;
const jurisdictionName = (code) => { try { return new Intl.DisplayNames(["en"], { type: "region" }).of(code.toUpperCase()); } catch { return code.toUpperCase(); } };

// One law named and not held: how many changes wait for it, and what a person decides about it.
function waitingLaw(law, every, redraw) {
  const slot = el("div", { class: "waiting-slot" });
  const roles = app.me.agent ? [] : app.me.roles;
  const mayPropose = roles.includes("reviewer"), mayApprove = roles.includes("approver");
  const decide = async (body, said) => {
    const saved = await api("/api/law-links", { method: "POST", body: { key: law.key, expected_revision: law.revision, ...body } });
    if (!saved.ok) return toast(message(saved));
    toast(said);
    redraw();
  };
  const opener = (text, draw, cls = "") => {
    const button = el("button", { type: "button", class: cls, text, "aria-expanded": "false" });
    button.addEventListener("click", () => {
      const was = button.getAttribute("aria-expanded") === "true";
      law.openers.forEach((b) => b.setAttribute("aria-expanded", "false"));
      if (was) return slot.replaceChildren();
      button.setAttribute("aria-expanded", "true");
      slot.replaceChildren(draw(() => { button.setAttribute("aria-expanded", "false"); slot.replaceChildren(); button.focus(); }));
      const first = slot.querySelector("input, select, button");
      if (first) first.focus();
    });
    law.openers.push(button);
    return button;
  };
  law.openers = [];
  const said = (c) => `${c.effect === "inserted" ? `New ${c.inserted.join(", ")}, at ${c.section}` : `${c.section}: ${changeLabel(c.effect).toLowerCase()}`}${c.asserting ? ` by ${c.asserting}` : ""}`;
  // Each change, the section it names, and where that is in the document chosen: checked one by one.
  const matchForm = (cancel) => {
    const box = el("div");
    const finder = documentFinder("The document that is this law", async (d) => {
      box.replaceChildren();
      if (!d) return;
      const found = await api(`/api/law-links/places?${new URLSearchParams({ key: law.key, document: d.id })}`);
      if (finder.picked() !== d) return;
      if (!found.ok) return box.replaceChildren(el("p", { role: "alert", text: message(found) }));
      const places = citeProvisions(found.data.provisions);
      const pickers = {};
      const rows = law.changes.map((c) => {
        const pick = el("select", { "aria-label": `Where ${c.section} is in the law's text` }, el("option", { value: "", text: "Choose the section" }), el("option", { value: "none", text: "Not in this text" }),
          found.data.provisions.map((p) => el("option", { value: p.locator, text: [places.cite(p.locator), p.heading].filter(Boolean).join(" · ").slice(0, 80) })));
        pick.value = found.data.places[c.event_id] || "";
        pickers[c.event_id] = pick;
        const whole = c.section === "the whole law";
        return el("li", {}, el("div", {}, said(c), el("div", { class: "muted small", text: `Recorded on ${c.recorded_on}` })), whole ? el("span", { class: "muted", text: "The whole law" }) : pick);
      });
      const comment = el("textarea", { rows: 2, maxlength: "2000" });
      box.append(
        el("p", { class: "muted small", text: "Check each section against the law's text. A section found by its number is filled in for you; it may not be the right one." }),
        el("ul", { class: "waiting-places" }, rows), field("Why this is the same law (optional)", comment),
        el("p", { class: "editor-actions" }, el("button", { class: "primary", type: "button", text: "Propose this match", on: { click: () => {
          const open = law.changes.find((c) => c.section !== "the whole law" && !pickers[c.event_id].value);
          if (open) { toast(`Choose where ${open.section} is, or “Not in this text”`); return pickers[open.event_id].focus(); }
          const sections = Object.fromEntries(law.changes.map((c) => [c.event_id, pickers[c.event_id].value === "none" ? { not_in_text: true } : { locator: pickers[c.event_id].value }]));
          return decide({ action: "match", status: "proposed", document: d.id, sections, comment: comment.value }, "Match proposed: another account confirms it");
        } } })));
    });
    const suggested = law.same_named.length ? el("p", { class: "muted small" }, "Same name here: ", law.same_named.flatMap((d) => [el("button", { type: "button", class: "small", text: d.title, on: { click: () => finder.choose(d) } }), " "])) : null;
    return el("div", {}, el("div", { class: "editor-field" }, el("span", { class: "editor-label", text: "Find the document by its title" }), finder.box), suggested, box,
      el("p", {}, el("button", { type: "button", class: "small", text: "Cancel", on: { click: cancel } })));
  };
  const joinForm = (cancel) => {
    const choices = every.filter((x) => x.key !== law.key && x.jurisdiction === law.jurisdiction);
    const other = el("select", {}, choices.map((x) => el("option", { value: x.key, text: lawName(x) })));
    return choices.length ? el("div", {}, field("The same law as", other),
      el("p", { class: "editor-actions" }, el("button", { class: "primary", type: "button", text: "Join the two names", on: { click: () => decide({ action: "join", target: other.value }, "Joined: both names are kept as cited") } }),
        el("button", { type: "button", text: "Cancel", on: { click: cancel } })))
      : el("div", {}, el("p", { text: "No other name is waiting for this country." }), el("button", { type: "button", class: "small", text: "Cancel", on: { click: cancel } }));
  };
  const doc = (x) => el("a", { href: `#/doc/${encodeURIComponent(x.document)}`, text: x.title });
  const mine = law.pending && law.pending.author === app.me.email;
  const places = (state, open = false) => el("details", { class: "form-more", open }, el("summary", { text: `The ${plural(law.changes.length, "change", "changes")} and where each is` }),
    el("ul", { class: "waiting-places" }, law.changes.map((c) => {
      const at = (state.sections || {})[c.event_id];
      const where = !at ? "Not placed yet" : at.insert_after ? `After ${at.insert_after}` : at.locators ? at.locators.join(", ") : c.section === "the whole law" ? "The whole law" : "Not in the law's text";
      return el("li", {}, el("div", { text: said(c) }), el("span", { class: "muted", text: where }));
    })));
  return el("li", { class: "waiting-law" },
    el("div", { class: "waiting-head" },
      el("div", {}, el("strong", { text: lawName(law) }),
        el("div", { class: "muted small", text: `${jurisdictionName(law.jurisdiction)}. ${law.waiting ? `${plural(law.waiting, "change", "changes")} waiting` : "No change waiting"}` })),
      el("div", { class: "editor-actions" },
        mayPropose && law.waiting && !law.pending ? opener("Match to a document", matchForm) : null,
        mayPropose && law.waiting && !law.pending && !law.live ? opener("Same law as another name", joinForm) : null)),
    law.names.filter((n) => n.key !== law.key).map((n) => el("p", { class: "small" }, `Also named: ${n.name} `,
      mayPropose && !law.live && !law.pending ? el("button", { type: "button", class: "small", text: "Take apart", "aria-label": `Take ${n.name} apart`, on: { click: () => decide({ action: "separate", key: n.key, expected_revision: n.revision }, "Taken apart") } }) : null)),
    law.pending ? el("div", { class: "waiting-state" }, el("p", {}, `${operatorName(law.pending.author)} proposes that this is `, doc(law.pending), ". ", mine ? "Another account confirms it." : mayApprove ? "" : "An approver confirms it."), places(law.pending, true),
      mayApprove && !mine ? el("p", { class: "editor-actions" },
        el("button", { class: "primary", type: "button", text: "Confirm this match", on: { click: () => decide({ action: "match", status: "reviewed" }, "Matched: the changes are on that law now") } }),
        el("button", { class: "danger", type: "button", text: "Reject", on: { click: () => decide({ action: "match", status: "rejected" }, "Match rejected") } })) : null) : null,
    law.live ? el("div", { class: "waiting-state" }, el("p", {}, "Matched to ", doc(law.live), "."), places(law.live),
      mayApprove ? opener("Undo this match", (cancel) => {
        const why = el("textarea", { rows: 2, maxlength: "2000" });
        return el("div", {}, el("p", { text: "The changes go back to waiting and keep everything recorded in them. Answers about that law's text stop counting." }), field("What was wrong", why),
          el("p", { class: "editor-actions" }, el("button", { class: "danger", type: "button", text: "Undo the match", on: { click: () => (why.value.trim() ? decide({ action: "undo", comment: why.value }, "Undone: the changes wait again") : (toast("Say what was wrong"), why.focus())) } }),
            el("button", { type: "button", text: "Cancel", on: { click: cancel } })));
      }, "small") : null) : null,
    slot,
    law.history.length ? el("details", { class: "form-more" }, el("summary", { text: "History" }),
      el("ul", { class: "small" }, law.history.map((h) => el("li", { text: `${{ join: "Joined to another name", separate: "Taken apart", match: { proposed: "Match proposed", reviewed: "Match confirmed", rejected: "Match rejected" }[h.status], undo: "Match undone" }[h.action]}${h.target && h.action !== "join" ? ` (${h.target})` : ""}, ${operatorName(h.author)}, ${ago(h.at)}${h.comment ? `: ${h.comment}` : ""}` })))) : null);
}

function waitingList(laws, redraw) {
  return el("ul", { class: "waiting-laws" }, laws.map((law) => waitingLaw(law, laws, redraw)));
}

// On a document's Status and changes page: the laws its own changes wait for. Nothing where there are none.
function waitingCard(actId, redraw) {
  const box = el("div");
  api("/api/law-links").then((result) => {
    if (!result.ok) return;
    app.names = { ...(app.names || {}), ...result.data.names };
    const mine = result.data.laws.filter((law) => law.changes.some((c) => c.document === actId));
    if (!mine.length) return;
    box.append(el("div", { class: "card" }, el("h3", { text: "Waiting for the main law" }),
      el("ul", { class: "waiting-laws" }, mine.map((law) => waitingLaw(law, result.data.laws, redraw)))));
  }).catch(() => {});
  return box;
}

// A line above the work queue, only while changes wait for a law.
function waitingNotice() {
  const box = el("div");
  api("/api/law-links").then((result) => {
    if (!result.ok) return;
    const open = result.data.laws.filter((law) => law.waiting || law.pending), asked = open.filter((law) => law.pending).length;
    if (!open.length) return;
    const count = open.reduce((sum, law) => sum + law.waiting, 0);
    box.append(el("div", { class: "card" }, el("h3", { text: "Waiting for the main law" }),
      el("p", {}, `${plural(count, "change waits", "changes wait")} for ${plural(open.length, "law", "laws")} not in the workbench. `, asked ? pill("warn", `${plural(asked, "match", "matches")} to confirm`) : null),
      el("p", {}, el("a", { href: "#/waiting", text: "Open the list" }))));
  }).catch(() => {});
  return box;
}

async function waitingView() {
  const turn = ++app.turn;
  setCrumbs(el("a", { href: "#/queue", text: "Work queue" }), "Waiting for the main law");
  const { data } = await viewData("/api/law-links");
  if (turn !== app.turn) return;
  app.names = { ...(app.names || {}), ...data.names };
  main(el("div", { class: "card" }, el("h2", { text: "Waiting for the main law" }),
    el("p", { class: "muted", text: "Laws that recorded changes are made to, and that are not in the workbench. Once a law is added, match its name to it and check each section; another account confirms. Until then readers see the changes on the earlier Act only." }),
    data.laws.length ? waitingList(data.laws, () => route()) : el("p", { text: "No change is waiting for a law." })));
}

// On the page of an Act whose words went into another law: what later Acts did to them there.
function laterChangesCard(data, actions) {
  const rows = data.events.filter((e) => e.event.change && e.event.affected_work !== data.work
    && (e.recorded_on === data.work || (e.event.change.put_in_by || {}).work === data.work));
  if (!rows.length) return null;
  const places = citeProvisions(data.provisions);
  const groups = {};
  for (const e of rows) (groups[e.event.change.affected_citation || e.event.affected_work] ||= []).push(e);
  return el("div", { class: "card" }, el("h3", { text: "Later changes to words this Act put into another law" }),
    el("p", { class: "muted", text: "These are changes to the other law. This Act's own text stays as published." }),
    el("div", { class: "changes-box" }, Object.entries(groups).map(([law, list]) => el("div", { class: "changes-group" }, el("h3", { text: `${law} · ${plural(list.length, "change", "changes")}` }),
      el("table", { class: "changes" },
        el("thead", {}, el("tr", {}, ["In that law", "Put in by this Act", "Change", "By", "From", "State", ""].map((h) => el("th", { text: h })))),
        el("tbody", {}, list.map((e) => {
          const c = e.event.change, [tone, word] = EVENT_STATUS[e.status] || ["medium", e.status];
          const put = c.put_in_by && c.put_in_by.work === data.work ? c.put_in_by.provision || places.cite(c.put_in_by.locator) : "None: older words";
          const where = c.affected_provision || (c.effect === "inserted" ? c.insert_after : (e.event.locators || []).join(", ")) || "the whole law";
          return el("tr", {},
            el("td", { text: c.effect === "inserted" ? `${(c.inserted || []).join(", ")} (at ${where})` : where }),
            el("td", { "data-label": "Put in by", text: put }),
            el("td", { "data-label": "Change" }, changeLabel(c.effect), c.amending_words ? el("details", { class: "amending-words" }, el("summary", { text: "Amending words" }), el("div", { text: c.amending_words })) : null),
            el("td", { "data-label": "By", text: [c.asserting_citation || e.event.asserting_work, c.asserting_provision].filter(Boolean).join(", ") }),
            el("td", { class: "nowrap", "data-label": "From", text: e.event.date_from || (e.event.conditions ? "on a condition" : "—") }),
            el("td", { "data-label": "State" }, pill(tone, word)),
            el("td", {}, ...actions(e)));
        })))))));
}
