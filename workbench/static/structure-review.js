"use strict";

// The structure review screen (M4, Area 03, E1): the original page, the reviewed words and the structure
// side by side, worked one issue at a time, and the pages sent back to preparation. It is the only
// client of the structure routes (read, preview, reading, save); the rules are the server's (workbench/structure_edits.py,
// structure_followups.py, structure_issues.py). Not one word of the law is typed here.
// Uses app.js's helpers. No inline handlers or style attributes (strict CSP).

const STRUCTURE_LEVELS = ["section", "subsection", "paragraph", "subparagraph"];
const STRUCTURE_FORMS = {
  merge_previous: ["merge", "Merge with the one before…"],
  change_parent: ["move", "Change level or parent…"],
  relink_entry: ["entry", "Relink this contents entry…"],
  remove_link: ["entry", "Remove this contents link…"],
  mark_range: ["range", "Mark a range…"],
  numbering_exception: ["start", "Start a section, numbering skips…"],
};

function structureNodeName(node) {
  if (!node) return "nothing";
  if (node.kind === "document") return "The whole text";
  const kind = node.kind === "contents_entry" ? "Contents entry" : node.kind[0].toUpperCase() + node.kind.slice(1).replaceAll("_", " ");
  const label = (node.label || "").trim().replace(/[.:]+$/, "");
  // The page prints the word itself: "Article 8", "Art. 8", "Ingingo ya 8", "SCHEDULE".
  if (/^\p{L}{2,}[.\s]/u.test(label) || label.toLowerCase() === node.kind) return [label, node.heading].filter(Boolean).join(" ");
  return [kind, label, node.heading].filter(Boolean).join(" ");
}

// The words of a line, folded, each with the byte it starts at: accents, case and punctuation read
// differently by two readers do not keep the same printed line apart. Works in any script.
function lineWords(text, from = 0) {
  const enc = new TextEncoder();
  let at = 0, bytes = from;
  return [...text.matchAll(/[\p{L}\p{N}\p{M}]+/gu)].map((m) => {
    bytes += enc.encode(text.slice(at, m.index)).length;
    at = m.index;
    const start = bytes;
    return { start, end: start + enc.encode(m[0]).length, word: m[0].normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase() };
  }).filter((w) => w.word);
}

// The one printed line where `words` begin, or how many could be it. A line is recorded on the page
// image by another reader, so it is matched by its words, and only a single match is shown: one of
// several would be a guess, and a guess is not where the words are printed.
function printedAt(printed, words) {
  let best = 0, found = [];
  for (const line of printed) {
    const own = lineWords(line.text).map((w) => w.word);
    for (let i = 0; i < own.length; i++) {
      let n = 0;
      while (n < words.length && i + n < own.length && own[i + n] === words[n]) n++;
      // The words run on to the end of the printed line, or end before it does.
      if (!n || (i + n < own.length && n < words.length)) continue;
      if (n < 3 && n < words.length && i > 0) continue;   // a word or two at a line's end is no evidence
      if (n > best) { best = n; found = [line]; }
      else if (n === best && found.at(-1) !== line) found.push(line);
    }
  }
  return { line: found.length === 1 ? found[0] : null, count: found.length };
}

async function structureView(actId, focusIssue = false) {
  const id = encodeURIComponent(actId), path = "/api/documents/" + id;
  const turn = ++app.turn;
  const doc = await viewData(path);
  if (turn !== app.turn) return;
  const data = doc.data, back = el("a", { class: "link-button", href: `#/doc/${id}`, text: "Back to the document" });
  setCrumbs(el("a", { href: "#/", text: "Documents" }), el("a", { href: `#/doc/${id}`, text: data.act.title }), "Structure");
  const refuse = (text, ...more) => main(el("section", { class: "card" }, el("h2", { text: "Structure" }), el("p", { role: "alert", text }), ...more, back));
  const claim = getClaimForDoc(actId);
  if (data.claim?.task === "status" && data.claim.account === app.me.email) {
    return refuse("You hold this work for legal status research only. Release it on the document page, then claim it for review.");
  }
  if (!data.structure_edit_enabled) return refuse("Structure corrections are not switched on for this document.");
  const mine = data.claim?.account === app.me.email, own = mine && data.claim.label === "unlabelled" && !app.me.agent;
  // Their own claim, taken in another browser: this one asks for it. Either browser may carry on, and a save made
  // on an older revision is refused whichever it comes from.
  const elsewhere = () => {
    const why = el("span", { class: "field-error", role: "alert" });
    const here = el("button", { type: "button", class: "primary", text: "Continue here", on: { click: async () => {
      here.disabled = true;
      const r = await api("/api/claims/" + encodeURIComponent(data.claim.work_id), { method: "POST", body: { label: "", task: "review" } });
      here.disabled = false;
      if (!r.ok) { why.textContent = message(r); return; }
      storeClaimTokens({ work_id: r.data.work_id, token: r.data.token, label: "unlabelled", expires_at: r.data.expires_at, documents: r.data.documents });
      structureView(actId, focusIssue);
    } } });
    return refuse("You hold this work in another browser. Continue here to correct its structure in this one.", el("p", {}, here, " ", why));
  };
  if (!mayCorrectStructure(actId, data)) {
    if (own) return elsewhere();
    // The claim is taken here, and the screen opens in its place.
    const banner = claimBanner(actId, data.claim, () => structureView(actId), { boundaries: true, reviewOnly: true, workId: data.act.work || actId, approved: Boolean(data.approved) });
    return refuse(data.claim && !mine ? "Another reviewer has this work in hand. Its structure can be corrected once they release it."
      : "Claim this work to correct its structure, so that no two reviewers change it at once.", ...(banner ? [banner] : []));
  }
  app.structureIssues = null;   // what is done here changes the number the page editor shows
  let r = await api(path + "/structure");
  if (turn !== app.turn) return;
  if (r.status === 403 && own) return elsewhere();
  if (!r.ok) return refuse(message(r));
  const current = r.data.current;
  if (current.structure_sha256 !== data.text_check.structure_sha256) return refuse("The structure has changed. Reload the page.");

  // ── The text, as bytes and as lines ─────────────────────────────────────────────────────────────
  const enc = new TextEncoder(), dec = new TextDecoder("utf-8");
  const bytes = enc.encode(current.text);
  const words = (start, end) => dec.decode(bytes.subarray(start, end));
  const lines = [];
  for (const text of current.text.split("\n")) {
    const start = lines.length ? lines.at(-1).end + 1 : 0;
    lines.push({ start, end: start + enc.encode(text).length, text });
  }
  const lineAt = (byte) => {
    let low = 0, high = lines.length - 1;
    while (low < high) {
      const mid = (low + high + 1) >> 1;
      if (lines[mid].start <= byte) low = mid; else high = mid - 1;
    }
    return low;
  };
  const unitAt = (byte) => r.data.units.find((u) => u.start <= byte && byte < u.end);
  const pageNumbers = data.pages.length ? data.pages.map((p) => p.page) : [...new Set(r.data.units.map((u) => u.page))];

  // ── What is being proposed ──────────────────────────────────────────────────────────────────────
  const savedOps = JSON.stringify(r.data.operations);
  let operations = r.data.operations, past = [], future = [];
  // Several numbers with one cause are one issue until the reviewer asks to see each.
  const each = new Set();
  let asked = [];   // the list as the server grouped it
  const spread = (list) => (asked = list).flatMap((i) => (i.members.some((m) => each.has(m.id)) ? i.members : [i]));
  let shown = current.nodes, issues = spread(r.data.issues), look = null, lookError = "", generation = 0, lastSave = null;
  let sel = { start: null, end: null, locator: null }, activeLine = 0, page = 0, busy = false;
  const query = parseHash().query;
  let issueId = query.get("issue"), panel = ["original", "words", "tree"].includes(query.get("panel")) ? query.get("panel") : "words";
  const changed = () => JSON.stringify(operations) !== savedOps;
  const byLocator = () => new Map(shown.map((n) => [n.locator, n]));
  const button = (text, click, attrs = {}) => el("button", { type: "button", text, on: { click }, ...attrs });
  const draftId = "oa-structure:" + app.me.email + ":" + actId;
  const workId = data.claim?.work_id || claim.work_id || actId;

  const announce = el("p", { class: "sr-only", role: "status", "aria-live": "polite" });
  const say = (text) => { announce.textContent = ""; announce.textContent = text; };

  // In this tab, so an unsaved correction is asked about first; it is kept as a draft either way.
  const editPage = el("a", { class: "link-button" });

  // ── Header ──────────────────────────────────────────────────────────────────────────────────────
  const pageCount = el("span"), issueCount = el("span");
  const head = el("header", { class: "sr-head" },
    el("h2", { text: data.act.title }),
    el("p", { class: "sr-meta" },
      el("span", { text: data.component?.display_label || "Structure" }),
      pageCount, issueCount, el("span", { text: "Structure revision " + r.data.revision })),
    editPage, back);

  // ── Original page ───────────────────────────────────────────────────────────────────────────────
  const image = el("img", { alt: "", draggable: "false" });
  const lineBox = el("div", { class: "region line", hidden: true });
  const frame = el("div", { class: "sr-frame" }, image, lineBox);
  const pageNote = el("p", { class: "sr-note", role: "status" });
  const zoomLabel = el("output", { "aria-label": "Zoom" });
  const pagePick = el("select", { "aria-label": "Original page" },
    pageNumbers.map((n) => el("option", { value: String(n), text: "Page " + n })));
  let zoom = 100, placeNote = "", place = null;   // place: the page and words now looked for on the image
  const printed = new Map();   // page -> its printed lines, asked for once
  const printedLines = (n) => {
    if (!printed.has(n)) printed.set(n, api(path + "/pages/" + n + "/lines").then((a) => { if (!a.ok) throw new Error(message(a)); return a.data.lines; }));
    return printed.get(n);
  };
  // Lights the printed line, where one is recorded, and says in words where to look where none is.
  async function showPlace() {
    const wanted = place;
    lineBox.hidden = true;
    const say = (text) => { if (wanted === place) { placeNote = text; if (!image.hidden && image.complete) pageNote.textContent = text; } };
    if (!wanted) return say("Between two units of the page. No printed place.");
    let recorded;
    try { recorded = await printedLines(wanted.page); }
    catch { printed.delete(wanted.page); return say(wanted.look + ". Its position on the page image could not be loaded."); }
    if (wanted !== place) return;
    if (!recorded.length) return say(wanted.look + ". No position on the page image is recorded for this page.");
    const { line, count } = printedAt(recorded, wanted.words);
    if (!line) return say(wanted.look + (count ? ". " + count + " printed lines begin with these words, so none is marked." : ". No recorded printed line has these words, so none is marked."));
    say("Marked on the page: the printed line with these words, as another reader recorded it.");
    if (page !== wanted.page || image.hidden) return;
    placeBox(lineBox, line.box);
    const top = lineBox.offsetTop, height = pageBox.clientHeight;
    if (top < pageBox.scrollTop + 20 || top + lineBox.offsetHeight > pageBox.scrollTop + height - 20) pageBox.scrollTop = Math.max(0, top - height / 3);
  }
  const setZoom = (value) => {
    zoom = Math.max(75, Math.min(400, value));
    zoomLabel.textContent = zoom + "%";
    frame.style.width = zoom + "%";
  };
  const showPage = (n) => {
    if (!pageNumbers.includes(n)) return;
    pageCount.textContent = "Page " + n + " of " + pageNumbers.length;
    if (n === page) return;
    page = n;
    preparePage();
    lineBox.hidden = true;
    pagePick.value = String(n);
    editPage.href = `#/doc/${id}/page/${n}`;
    editPage.textContent = "Edit page " + n;
    const scan = image;
    scan.hidden = false;
    scan.alt = "Original page " + n;
    pageNote.textContent = "Loading the original…";
    scan.onload = () => { if (page === n) { pageNote.textContent = placeNote; if (place?.page === n) showPlace(); } };
    scan.onerror = () => { if (page === n) { scan.hidden = true; pageNote.textContent = "The original page is not available here. Its printed place cannot be checked on this screen."; } };
    scan.src = path + "/pages/" + n + "/image";
  };
  pagePick.addEventListener("change", () => showPage(Number(pagePick.value)));
  // The image is moved by dragging, by the scroll bars, or with the arrow keys once the box has focus.
  const pageBox = el("div", { class: "sr-scroll sr-page-box", tabindex: "0", role: "group", "aria-label": "Page image. Drag, scroll or use the arrow keys to move around it. Press a printed line to select its words." }, frame);
  let drag = null;
  pageBox.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    drag = { x: event.clientX, y: event.clientY, left: pageBox.scrollLeft, top: pageBox.scrollTop, moved: false };
    pageBox.setPointerCapture(event.pointerId);
    pageBox.classList.add("is-dragging");
  });
  pageBox.addEventListener("pointermove", (event) => {
    if (!drag) return;
    if (Math.abs(event.clientX - drag.x) + Math.abs(event.clientY - drag.y) > 4) drag.moved = true;
    if (!drag.moved) return;
    pageBox.scrollLeft = drag.left - (event.clientX - drag.x);
    pageBox.scrollTop = drag.top - (event.clientY - drag.y);
  });
  for (const name of ["pointerup", "pointercancel"]) pageBox.addEventListener(name, (event) => {
    if (name === "pointerup" && drag && !drag.moved && !image.hidden) pickPrinted(event);
    drag = null;
    pageBox.classList.remove("is-dragging");
  });
  // A printed line pressed on the image selects its words in the other two panels.
  async function pickPrinted(event) {
    const box = image.getBoundingClientRect(), n = page;
    const x = (event.clientX - box.left) / box.width, y = (event.clientY - box.top) / box.height;
    let recorded;
    try { recorded = await printedLines(n); } catch { return; }
    const line = recorded.find((l) => x >= l.box[0] && x <= l.box[2] && y >= l.box[1] && y <= l.box[3]);
    if (!line || n !== page) return;
    const wanted = lineWords(line.text).map((w) => w.word), hits = [];
    for (const unit of r.data.units.filter((u) => u.page <= n && n <= u.last_page)) {
      const own = lineWords(words(unit.start, unit.end), unit.start);
      for (let i = 0; wanted.length && i + wanted.length <= own.length; i++) {
        if (wanted.every((w, j) => own[i + j].word === w)) hits.push([own[i].start, own[i + wanted.length - 1].end]);
      }
    }
    if (hits.length !== 1) return say(hits.length ? "These words are in the text more than once. Pick the line in the reviewed words." : "The reviewed words do not have this printed line as it is recorded. Compare them.");
    selectRange(hits[0][0], hits[0][1], "original");
    sel.picked = true;
    syncAddress();
    say("Selected: " + words(...hits[0]).slice(0, 120));
  }
  const step = (by) => showPage(pageNumbers[Math.max(0, Math.min(pageNumbers.length - 1, pageNumbers.indexOf(page) + by))]);
  const originalPanel = el("section", { class: "sr-panel sr-p-original", "aria-label": "Original page" },
    el("h3", { text: "Original page" }),
    el("div", { class: "sr-tools" },
      button("←", () => step(-1), { "aria-label": "Previous page" }), pagePick, button("→", () => step(1), { "aria-label": "Next page" }),
      button("−", () => setZoom(zoom - 25), { "aria-label": "Zoom out" }), zoomLabel,
      button("+", () => setZoom(zoom + 25), { "aria-label": "Zoom in" }), button("Fit", () => setZoom(100), { "aria-label": "Fit the page to the panel" })),
    pageBox, pageNote);

  // ── Reviewed words ──────────────────────────────────────────────────────────────────────────────
  const lineEls = lines.map((line, i) => el("div", { class: "sr-line", "data-i": String(i), dir: "auto" },
    el("span", { class: "sr-text", text: line.text || "\u00a0" })));
  const wordsBox = el("div", { class: "sr-scroll sr-words", tabindex: "0", role: "group",
    "aria-label": "Reviewed words, read only. Up and Down move line by line; Enter selects the provision the line is in." }, lineEls);
  const placeLine = el("p", { class: "sr-note" });   // moves are announced once, through `announce`
  let painted = [], markedLine = -1, activeEl = null;
  const paint = (start, end, scroll) => {
    for (const i of painted) lineEls[i].classList.remove("is-selected");
    if (markedLine >= 0) lineEls[markedLine].querySelector(".sr-text").replaceChildren(lines[markedLine].text || "\u00a0");
    painted = []; markedLine = -1;
    if (start === null) return;
    const first = lineAt(start), last = lineAt(Math.max(start, end - 1));
    for (let i = first; i <= last; i++) { lineEls[i].classList.add("is-selected"); painted.push(i); }
    const line = lines[first];
    if (first === last && end > start && (start > line.start || end < line.end)) {
      lineEls[first].querySelector(".sr-text").replaceChildren(words(line.start, start),
        el("mark", { text: words(start, Math.min(end, line.end)) }), words(Math.min(end, line.end), line.end));
      markedLine = first;
    }
    if (scroll) wordsBox.scrollTop = Math.max(0, lineEls[first].offsetTop - wordsBox.clientHeight / 3);
  };
  const ownerOf = (byte) => shown.findLast((n) => n.kind !== "document" && n.start_byte <= byte && byte < n.end_byte);
  const describePlace = (byte) => {
    const unit = unitAt(byte), owner = ownerOf(byte);
    if (!unit) { place = null; showPlace(); return "Between two units of the page."; }
    const lineNo = words(unit.start, byte).split("\n").length;
    const pages = unit.page + (unit.last_page !== unit.page ? "–" + unit.last_page : "");
    place = { page: unit.page, look: "Find line " + lineNo + " of unit " + (unit.unit + 1) + " on page " + pages,
      words: lineWords(words(byte, unit.end)).slice(0, 40).map((w) => w.word) };
    showPlace();
    return "Page " + pages + " · unit " + (unit.unit + 1) + " · line " + lineNo + (unit.joined ? " · joined across pages" : "") +
      " · in " + (owner ? structureNodeName(owner) : "no provision");
  };
  const setActiveLine = (i, scroll) => {
    activeLine = Math.max(0, Math.min(lines.length - 1, i));
    activeEl?.classList.remove("is-active");
    activeEl = lineEls[activeLine];
    activeEl.classList.add("is-active");
    if (scroll) {
      const top = activeEl.offsetTop, bottom = top + activeEl.offsetHeight;
      if (top < wordsBox.scrollTop) wordsBox.scrollTop = top;
      else if (bottom > wordsBox.scrollTop + wordsBox.clientHeight) wordsBox.scrollTop = bottom - wordsBox.clientHeight;
    }
    const text = describePlace(lines[activeLine].start);
    placeLine.textContent = text;
    const unit = unitAt(lines[activeLine].start);
    if (unit) showPage(unit.page);
    return text;
  };
  const drawStarts = () => {
    for (const chip of wordsBox.querySelectorAll(".sr-start")) chip.remove();
    const before = new Map(current.nodes.map((n) => [n.locator, n]));
    const seen = new Set();
    for (const node of shown) {
      if (node.kind === "document" || node.kind === "contents_entry") continue;
      // Each place gets one label, and a line that opens two provisions ("7. (1) …") has both.
      if (seen.has(node.start_byte)) continue;
      seen.add(node.start_byte);
      const chip = el("button", { type: "button", class: "sr-start" + (before.has(node.locator) ? "" : " is-new"), tabindex: "-1",
        text: structureNodeName({ ...node, heading: "" }), title: "Select " + structureNodeName(node),
        on: { click: (event) => { event.stopPropagation(); selectNode(node.locator, "words"); } } });
      const line = lineEls[lineAt(node.start_byte)], last = [...line.querySelectorAll(".sr-start")].at(-1);
      if (last) last.after(chip); else line.prepend(chip);
    }
  };
  wordsBox.addEventListener("click", (event) => {
    const line = event.target.closest(".sr-line");
    if (!line) return;
    setActiveLine(Number(line.dataset.i), false);
    const at = lines[activeLine];
    sel = { start: at.start, end: at.end, locator: ownerOf(at.start)?.locator || null, picked: true };
    paint(at.start, at.end, false);
    markTree(false);
    drawMore();   // its buttons act on the selection: they must name the one just made
    syncAddress();
  });
  wordsBox.addEventListener("keydown", (event) => {
    const move = { ArrowDown: 1, ArrowUp: -1, PageDown: 12, PageUp: -12 }[event.key];
    if (move) { event.preventDefault(); say(setActiveLine(activeLine + move, true)); }
    else if (event.key === "Home" && event.ctrlKey) { event.preventDefault(); say(setActiveLine(0, true)); }
    else if (event.key === "End" && event.ctrlKey) { event.preventDefault(); say(setActiveLine(lines.length - 1, true)); }
    else if (event.key === "Enter") {
      event.preventDefault();
      const owner = ownerOf(lines[activeLine].start);
      if (owner) selectNode(owner.locator, "words"); else say("This line is in no provision.");
    } else issueKeys(event);
  });
  const wordsPanel = el("section", { class: "sr-panel sr-p-words", "aria-label": "Reviewed words" },
    el("h3", { text: "Reviewed words" }), wordsBox, placeLine);

  // ── Structure tree ──────────────────────────────────────────────────────────────────────────────
  const tree = el("ul", { class: "sr-tree", role: "tree", "aria-label": "Structure" });
  const treeBox = el("div", { class: "sr-scroll" }, tree);
  const closedByDefault = new Set(["section", "article", "contents", "regulation", "rule"]);
  const open = new Map();   // locator -> true|false, where the reviewer (or a selection) decided
  let treeFocus = null;
  const badgeFor = (node, before) => {
    const was = before.get(node.locator);
    if (!was) return "new";
    if (was.parent !== node.parent || was.kind !== node.kind) return "moved";
    if (node.end_byte < was.end_byte) return "ends earlier";
    if (node.end_byte > was.end_byte) return "ends later";
    if (node.start_byte !== was.start_byte) return "starts elsewhere";
    if (node.target !== was.target) return "relinked";
    return "";
  };
  const drawTree = () => {
    const kids = new Map(), before = new Map(current.nodes.map((n) => [n.locator, n])), now = byLocator();
    for (const node of shown) {
      if (node.kind === "document") continue;
      if (!kids.has(node.parent)) kids.set(node.parent, []);
      kids.get(node.parent).push(node);
    }
    const build = (node, level) => {
      const children = kids.get(node.locator) || [];
      const isOpen = open.has(node.locator) ? open.get(node.locator) : !closedByDefault.has(node.kind);
      const badge = changed() ? badgeFor(node, before) : "";
      const name = node.kind === "contents_entry"
        ? "Contents " + (node.label || node.heading || node.locator) + " → " + (node.target ? structureNodeName(now.get(node.target)) : "nothing")
        : structureNodeName(node);
      const item = el("li", { role: "treeitem", "data-loc": node.locator, "aria-level": String(level), tabindex: "-1",
        "aria-selected": String(node.locator === sel.locator), "aria-expanded": children.length ? String(isOpen) : null },
        el("div", { class: "sr-row" },
          el("span", { class: "sr-twist", "aria-hidden": "true", text: children.length ? (isOpen ? "▾" : "▸") : "" }),
          el("span", { class: "sr-name", dir: "auto", text: name }),
          node.page_start ? el("span", { class: "sr-page", text: "p. " + node.page_start }) : null,
          badge ? el("span", { class: "sr-badge", text: badge }) : null));
      if (children.length) item.append(el("ul", { role: "group", hidden: !isOpen }, children.map((child) => build(child, level + 1))));
      return item;
    };
    tree.replaceChildren(...(kids.get(shown[0]?.locator) || []).map((node) => build(node, 1)));
    const keep = (treeFocus && tree.querySelector(`[data-loc="${CSS.escape(treeFocus)}"]`)) || tree.querySelector('[aria-selected="true"]') || tree.querySelector('[role="treeitem"]');
    if (keep) keep.tabIndex = 0;
  };
  const itemOf = (locator) => (locator ? tree.querySelector(`[data-loc="${CSS.escape(locator)}"]`) : null);
  const visibleItems = () => [...tree.querySelectorAll('[role="treeitem"]')].filter((item) => !item.closest("ul[hidden]"));
  const toggle = (item, to) => {
    const group = item.querySelector(":scope > ul");
    if (!group) return;
    const next = to ?? group.hidden;
    group.hidden = !next;
    item.setAttribute("aria-expanded", String(next));
    item.querySelector(".sr-twist").textContent = next ? "▾" : "▸";
    open.set(item.dataset.loc, next);
  };
  const focusItem = (item) => {
    for (const other of tree.querySelectorAll('[tabindex="0"]')) other.tabIndex = -1;
    item.tabIndex = 0;
    treeFocus = item.dataset.loc;
    item.focus({ preventScroll: true });
    const row = item.querySelector(".sr-row"), top = row.offsetTop, bottom = top + row.offsetHeight;
    if (top < treeBox.scrollTop) treeBox.scrollTop = top;
    else if (bottom > treeBox.scrollTop + treeBox.clientHeight) treeBox.scrollTop = bottom - treeBox.clientHeight;
  };
  const markTree = (scroll) => {
    for (const item of tree.querySelectorAll('[aria-selected="true"]')) item.setAttribute("aria-selected", "false");
    const item = itemOf(sel.locator);
    if (!item) return;
    item.setAttribute("aria-selected", "true");
    for (let up = item.parentElement.closest('[role="treeitem"]'); up; up = up.parentElement.closest('[role="treeitem"]')) toggle(up, true);
    if (document.activeElement?.closest?.(".sr-tree") !== tree) {
      for (const other of tree.querySelectorAll('[tabindex="0"]')) other.tabIndex = -1;
      item.tabIndex = 0;
    }
    if (scroll) treeBox.scrollTop = Math.max(0, item.querySelector(".sr-row").offsetTop - treeBox.clientHeight / 3);
  };
  tree.addEventListener("click", (event) => {
    const item = event.target.closest('[role="treeitem"]');
    if (!item) return;
    if (event.target.closest(".sr-twist")) toggle(item); else selectNode(item.dataset.loc, "tree");
    focusItem(item);
  });
  tree.addEventListener("keydown", (event) => {
    const item = event.target.closest('[role="treeitem"]');
    if (!item) return;
    const items = visibleItems(), at = items.indexOf(item);
    const go = (next) => { if (next) { event.preventDefault(); focusItem(next); selectNode(next.dataset.loc, "tree"); } };
    if (event.key === "ArrowDown") go(items[at + 1]);
    else if (event.key === "ArrowUp") go(items[at - 1]);
    else if (event.key === "Home") go(items[0]);
    else if (event.key === "End") go(items.at(-1));
    else if (event.key === "ArrowRight") {
      event.preventDefault();
      if (item.getAttribute("aria-expanded") === "false") toggle(item, true); else go(item.querySelector(":scope > ul > li"));
    } else if (event.key === "ArrowLeft") {
      event.preventDefault();
      if (item.getAttribute("aria-expanded") === "true") toggle(item, false); else go(item.parentElement.closest('[role="treeitem"]'));
    } else if (event.key === "Enter" || event.key === " ") { event.preventDefault(); selectNode(item.dataset.loc, "tree"); }
    else issueKeys(event);
  });
  const treePanel = el("section", { class: "sr-panel sr-p-tree", "aria-label": "Structure" },
    el("h3", { text: "Structure" }), treeBox);

  // One selection drives all three panels. `from` is the panel the reviewer acted in: it keeps its place.
  function selectNode(locator, from) {
    const node = byLocator().get(locator);
    if (!node) return;
    sel = { start: node.start_byte, end: node.end_byte, locator, picked: true };
    paint(node.start_byte, node.end_byte, from !== "words");
    setActiveLine(lineAt(node.start_byte), false);
    if (node.page_start) showPage(node.page_start);
    markTree(from !== "tree");
    drawMore();
    syncAddress();
    say(structureNodeName(node) + " selected" + (node.page_start ? ", page " + node.page_start : "") + ".");
  }
  function selectRange(start, end, from) {
    const owner = ownerOf(start);
    sel = { start, end, locator: owner?.locator || null };
    paint(start, end, from !== "words");
    setActiveLine(lineAt(start), false);
    placeLine.textContent = describePlace(start);   // the words themselves, not the start of their line
    markTree(from !== "tree");
    drawMore();
  }

  // ── The issue ───────────────────────────────────────────────────────────────────────────────────
  const issueTitle = el("h3", { class: "sr-issue-title", tabindex: "-1" });
  const issueBody = el("div", { class: "sr-choices" });
  const issueForm = el("div");
  const aside = el("p", { class: "muted small sr-aside" });
  const issueBar = el("section", { class: "sr-issue card", "aria-label": "Issue" }, issueTitle, issueBody, issueForm, aside);
  const drawAside = () => {
    const sorts = Object.entries(r.data.set_aside), total = sorts.reduce((sum, [, n]) => sum + n, 0);
    aside.hidden = !total;
    aside.textContent = "Not asked about: " + sorts.map(([sort, n]) => sort + " (" + n + ")").join(", ") + ".";
  };
  // The issue on screen. One answered by the correction in hand stays on screen, as answered, until the
  // reviewer moves on: the words and the structure still show what they just changed.
  let issueAt = 0, issueWords = "", issueParts = [];
  // A question asked before may now be asked with others, or without some of them: it is still open.
  const partsOf = (issue) => [issue.id, ...issue.members.map((m) => m.id)];
  const issueNow = () => issues.find((i) => i.id === issueId)
    || (issueId ? issues.find((i) => partsOf(i).some((part) => issueParts.includes(part))) || null : issues[0] || null);
  const startOp = (byte, kind, exception) => {
    if (kind === "section" && !exception) return { start_section: byte };
    const op = { start_character: words(0, byte).length };
    if (kind !== "section") op.kind = kind; else op.numbering_exception = true;
    return op;
  };
  function goIssue(by, focus = true) {
    if (!issues.length) { issueId = null; drawIssue(false); if (focus) issueTitle.focus(); return; }
    const here = issues.findIndex((i) => i.id === issueId);
    // From an answered issue, "next" is the one that took its place in the list.
    const to = here >= 0 ? here + by : by > 0 ? issueAt : issueAt - 1;
    issueId = issues[Math.max(0, Math.min(issues.length - 1, to))].id;
    drawIssue(true);
    if (focus) issueTitle.focus();
  }
  function issueKeys(event) {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key === "]") { event.preventDefault(); goIssue(1); }
    else if (event.key === "[") { event.preventDefault(); goIssue(-1); }
  }
  function drawIssue(show) {
    const issue = issueNow(), at = issue ? issues.indexOf(issue) : -1;
    issueForm.replaceChildren();
    if (!issue && issueId) {
      issueCount.textContent = issues.length + " issue" + (issues.length === 1 ? "" : "s") + " left";
      issueTitle.textContent = (changed() ? "Answered by the correction in hand: " : "Settled: ") + issueWords;
      issueBody.replaceChildren(
        el("p", { class: "muted", text: changed() ? "It is not saved yet. Check what it changes below, then save it or go on to the next issue." : "Your decision is recorded." }),
        el("span", { class: "sr-pair sr-nav" },
          button("Previous issue", () => goIssue(-1), { disabled: issueAt <= 0 || !issues.length }),
          button(issues.length ? "Next issue" : "Done", () => goIssue(1), { class: "primary" })));
      return;
    }
    issueId = issue?.id || null;
    if (issue) { issueAt = at; issueWords = issue.sentence; issueParts = partsOf(issue); }
    issueCount.textContent = issues.length ? "Issue " + (at + 1) + " of " + issues.length : r.data.stale ? "Check the correction again" : "No open issues";
    if (!issue) {
      issueTitle.textContent = changed() ? "No issue would be left open by this correction."
        : r.data.stale ? "The saved correction must be checked and saved again." : "No open issues in this text's structure.";
      issueBody.replaceChildren(el("p", { class: "muted", text: "Use More corrections for anything the list did not foresee." }));
      syncAddress();
      return;
    }
    issueTitle.textContent = issue.sentence;
    const owner = byLocator().get(issue.owner);
    const choices = [];
    for (const choice of issue.choices) {
      if (choice === "start_here") {
        // Only the levels the rules would accept here: one is a button, two are a button and a choice.
        const start = (kind) => change([...operations, startOp(issue.start_byte, kind, false)]);
        const level = el("select", { id: "sr-level", on: { change: () => { go.textContent = "Start " + level.value + " here"; } } },
          issue.starts.map((k) => el("option", { value: k, text: k })));
        const go = button("Start " + issue.starts[0] + " here", () => start(level.value), { "data-choice": choice });
        choices.push(issue.starts.length > 1 ? el("span", { class: "sr-pair" }, go, el("label", { for: "sr-level", text: "as" }), level) : go);
      } else if (choice === "edit_page") {
        choices.push(el("a", { class: "link-button", href: `#/doc/${id}/page/${issue.page}`, text: "Edit page " + issue.page, "data-choice": choice }));
      } else if (choice === "as_printed") {
        choices.push(button("The page prints it so", () => asPrinted(issue), { "data-choice": choice }));
      } else if (choice === "show_each") {
        choices.push(button("Show each of the " + issue.members.length, () => {
          for (const member of issue.members) each.add(member.id);
          issues = spread(asked);
          issueId = issue.members[0].id;
          drawIssue(true);
          issueTitle.focus();
        }, { "data-choice": choice }));
      } else if (choice === "mark_quotation") {
        choices.push(button("Mark as quoted words", () => change([...operations, { scope: "quotation", first: issue.node, last: issue.node }]), { "data-choice": choice }));
      } else if (choice === "keep_inside") {
        choices.push(button(issue.node ? "Keep it as a provision" : issue.kind === "marker_without_place" ? "Leave it as it is" : "Keep inside " + (owner ? structureNodeName({ ...owner, heading: "" }) : "this passage"),
          () => taskForm(issue, "keep_marker", "Why it stays as it is", "Record the reason"), { "data-choice": choice }));
      } else if (choice === "refer") {
        choices.push(button("Needs another review", () => taskForm(issue, "check_marker", "What the second reviewer should check", "Refer it"), { "data-choice": choice }));
      } else if (choice === "close_referral") {
        const mine = (issue.referred_by || "").toLowerCase() === app.me.email.toLowerCase();
        choices.push(el("p", { class: "muted", text: "Waiting for a second reviewer" + (issue.referred_by ? " (referred by " + issue.referred_by + ")" : "") + ". An open referral stops a new approval." }));
        if (!mine && issue.task) choices.push(button("Close the referral after checking", () => taskForm(issue, "resolve", "What you checked", "Close the referral"), { "data-choice": choice }));
      } else if (STRUCTURE_FORMS[choice]) {
        const [form, text] = STRUCTURE_FORMS[choice];
        choices.push(button(text, () => openMore(form), { "data-choice": choice }));
      }
    }
    const group = asked.find((i) => i.members.some((m) => m.id === issue.id));
    if (group) choices.push(button("Show the " + group.members.length + " together", () => {
      for (const member of group.members) each.delete(member.id);
      issues = spread(asked);
      issueId = group.id;
      drawIssue(true);
      issueTitle.focus();
    }, { "data-choice": "show_together" }));
    choices.push(el("span", { class: "sr-pair sr-nav" },
      button("Previous issue", () => goIssue(-1), { disabled: at <= 0 }),
      button("Next issue", () => goIssue(1), { disabled: at >= issues.length - 1 })));
    issueBody.replaceChildren(...choices);
    // The first choice is the likeliest answer to this kind of issue: it is the one made prominent.
    issueBody.querySelector("[data-choice]")?.classList.add("primary");
    if (show) {
      // A number in a table has no place of its own in the words: its table is shown.
      const unit = issue.start_byte === null && r.data.units.find((u) => u.page === issue.page && u.unit === issue.unit);
      if (issue.start_byte !== null) selectRange(issue.start_byte, issue.end_byte ?? issue.start_byte, "issue");
      else if (unit) selectRange(unit.start, unit.end, "issue");
      else { paint(null); if (issue.page) showPage(issue.page); }
      if (issue.page) showPage(issue.page);
    }
    syncAddress();
  }
  // The page prints what the text says: the warning is marked as looked at, as on the document's page.
  const asPrinted = (issue) => withBusy(async () => {
    const answer = await api(path + "/warnings", { method: "POST", body: { key: issue.warning, looked: true } });
    if (!answer.ok) { toast(message(answer)); return; }
    toast("Recorded: the page prints it so.");
    await refresh();
    issueTitle.focus();
  }, toast);
  // A recorded decision about one marker: why it stays, a referral, or the close of one. Saved at once,
  // apart from any boundary correction, as the server requires.
  // Answers with what stopped it, or nothing once it is recorded and the screen has caught up.
  async function recordTask(followup, why) {
    const body = { base: r.data.base, reason: why, followup };
    const first = await api(path + "/structure/preview", { method: "POST", body });
    if (!first.ok) return message(first);
    let second = null;
    try { second = await api(path + "/structure", { method: "POST", body: { ...body, command: first.data.command, comparison: first.data.comparison } }); } catch { second = null; }
    if (second && !second.ok) return message(second);
    if (!second?.data?.followup_revision) { await refresh(); return "Not confirmed. Check the tasks listed below before sending it again."; }
    toast("Recorded. " + plural(second.data.open_tasks, "task", "tasks") + " open.");
    await refresh();
    return "";
  }
  function taskForm(issue, kind, label, action) {
    const reason = el("textarea", { id: "sr-task-reason", rows: 2, maxlength: 1000, "aria-describedby": "sr-task-error" });
    const error = el("p", { id: "sr-task-error", class: "field-error", role: "alert" });
    const record = button(action, async () => {
      if (!reason.value.trim()) { error.textContent = "Write the reason first."; reason.focus(); return; }
      const followup = kind === "resolve" ? { kind, revision: issue.task } : { kind, indexes: issue.markers };
      await withBusy(async () => {
        error.textContent = await recordTask(followup, reason.value);
        if (!error.textContent) issueTitle.focus();
      }, (text) => { error.textContent = text; });
    }, { class: "primary" });
    issueForm.replaceChildren(el("div", { class: "sr-task" }, el("label", { for: "sr-task-reason", text: label }), reason, error,
      el("p", {}, record, " ", button("Cancel", () => { issueForm.replaceChildren(); issueTitle.focus(); }))));
    reason.focus();
  }

  // ── What the correction changes ─────────────────────────────────────────────────────────────────
  const outcome = el("p", { class: "sr-outcome", tabindex: -1, role: "status", "aria-live": "polite" });
  const outcomeDetail = el("details", { class: "sr-detail" });
  const describeOutcome = (answer) => {
    const parts = [];
    for (const pair of answer.changes) {
      const was = pair.before, now = pair.after;
      if ((was || now).kind === "document") continue;
      const name = structureNodeName({ ...(now || was), heading: "" });
      if (!was) parts.push(name + " added");
      else if (!now) parts.push(name + " removed");
      else if (was.parent !== now.parent || was.kind !== now.kind) parts.push(name + " moved");
      else if (now.end_byte < was.end_byte) parts.push(name + " ends earlier");
      else if (now.end_byte > was.end_byte) parts.push(name + " ends later");
      else if (now.target !== was.target) parts.push(name + " opens another provision");
      else parts.push(name + " changed");
    }
    const first = parts.slice(0, 4);
    if (parts.length > 4) first.push("and " + (parts.length - 4) + " more");
    first.push(answer.word_changes + " words changed");
    if (answer.affected_links.length) first.push(answer.affected_links.length + " contents link" + (answer.affected_links.length === 1 ? "" : "s") + " to check");
    const refs = (answer.incoming || []).reduce((sum, link) => sum + link.count, 0);
    if (refs) first.push(refs + " reference" + (refs === 1 ? "" : "s") + " here to recheck");
    if (answer.errors) first.push(answer.errors + " problem" + (answer.errors === 1 ? "" : "s") + " would block approval");
    first.push("needs a new approval by someone else");
    return first.join(" · ");
  };
  function drawOutcome() {
    outcomeDetail.replaceChildren();
    outcomeDetail.hidden = true;
    outcome.classList.toggle("is-error", Boolean(lookError));
    if (lookError) { outcome.textContent = lookError; return; }
    if (!changed() && !r.data.stale) { outcome.textContent = "Nothing is changed yet. The structure shown is the saved one."; return; }
    if (!look) { outcome.textContent = "Checking what this changes…"; return; }
    outcome.textContent = describeOutcome(look);
    const hold = look.denial_enabled && look.structural_denials;
    outcomeDetail.hidden = false;
    outcomeDetail.append(el("summary", { text: "Everything this changes" }), describeStructure(look),
      ...look.warnings.map((text) => el("p", { text })),
      ...look.boundaries.map((span) => el("p", { class: "structure-words", dir: "auto" }, "Page " + span.page + ": ", span.before,
        el("strong", { text: "⟦" + span.kind + " starts⟧" }), span.after)),
      el("p", { class: "muted", text: hold
        ? "Saving will at once suppress " + hold + " old link" + (hold === 1 ? "" : "s") + " or provision address" + (hold === 1 ? "" : "es") + " that this changes. The new targets stay private until approval."
        : "Saving does not switch off published links. If a public link leads to the wrong provision, tell an approver now." }));
  }
  async function lookNow() {
    const ticket = ++generation;
    tellReader();
    look = null; lookError = "";
    if (!changed() && !r.data.stale) { shown = current.nodes; issues = spread(r.data.issues); redraw(); return; }
    drawOutcome();
    const body = { base: r.data.base, operations, reason: reason.value.trim() ? reason.value : "" };
    let answer;
    try { answer = await api(path + "/structure/preview", { method: "POST", body }); }
    catch (error) { if (ticket === generation) { lookError = error.message; redraw(); } return null; }
    if (ticket !== generation) return null;
    if (!answer.ok) {
      const refused = answer.status === 422;
      const why = message(answer).replace(/^Change \d+\.\s*/, "");
      lookError = refused ? (changed() ? why : "The saved correction no longer fits the text. " + why)
        : message(answer) + (answer.status === 409 ? " Your correction is kept. Reload this screen to try it on the text as it now stands." : "");
      shown = current.nodes; issues = spread(r.data.issues);
      redraw();
      return refused ? false : null;
    }
    look = { body, ...answer.data };
    shown = look.proposed.nodes; issues = spread(look.issues);
    redraw();
    return look;
  }
  function remember() {
    app.dirty = changed() || Boolean(reason.value);
    try {
      if (changed()) sessionStorage.setItem(draftId, JSON.stringify({ base: r.data.base, scope: r.data.draft_scope, work: workId,
        document: actId, operations, reason: reason.value, at: new Date().toISOString() }));
      else sessionStorage.removeItem(draftId);
    } catch { /* The unsaved-work guard still applies. */ }
  }
  // A step the rules refuse is taken back at once, with the reason shown: nothing invalid is left in hand.
  async function change(next) {
    const held = future;
    past.push(operations); operations = next; future = []; lastSave = null;
    if ((await lookNow()) === false) {
      const why = lookError;
      operations = past.pop(); future = held;
      await lookNow();
      // Where the saved correction itself no longer fits, that is what stops every other one: it is said.
      if (!lookError) { lookError = "That correction cannot be made. " + why; drawOutcome(); }
    }
    remember();
  }

  // ── Saving ──────────────────────────────────────────────────────────────────────────────────────
  const reason = el("textarea", { id: "sr-reason", rows: 2, maxlength: 1000, "aria-describedby": "sr-reason-hint sr-reason-error" });
  const reasonError = el("p", { id: "sr-reason-error", class: "field-error", role: "alert" });
  const saveStatus = el("p", { role: "status", "aria-live": "polite" });
  const undo = button("Undo", () => { future.push(operations); operations = past.pop(); lastSave = null; remember(); lookNow(); (undo.disabled ? redo : undo).focus(); });
  const redo = button("Redo", () => { past.push(operations); operations = future.pop(); lastSave = null; remember(); lookNow(); (redo.disabled ? undo : redo).focus(); });
  const save = button("Save correction", async () => {
    reasonError.textContent = "";
    if (!changed() && !r.data.stale) { saveStatus.textContent = "There is nothing to save."; return; }
    if (!reason.value.trim()) { reasonError.textContent = "Write why this correction is right. It is kept with the correction and shown to the approver."; reason.focus(); return; }
    await withBusy(async () => {
      let body = lastSave;
      if (!body) {
        const fresh = await lookNow();
        if (!fresh) { saveStatus.textContent = "Not saved."; return; }
        if (fresh.word_changes !== 0) { saveStatus.textContent = "Not saved: the words would change."; return; }
        body = lastSave = { ...fresh.body, command: fresh.command, comparison: fresh.comparison };
      }
      let answer = null;
      try { answer = await api(path + "/structure", { method: "POST", body }); } catch { answer = null; }
      if (!answer?.ok || !answer.data?.revision) {
        if (answer && !answer.ok) { lastSave = null; saveStatus.textContent = message(answer) + (answer.status === 409 ? " Your correction is kept. Reload this screen to try it on the text as it now stands." : ""); }
        else saveStatus.textContent = "The save is not confirmed. Press Save correction again: it sends the same save and tells you if it had already arrived.";
        return;
      }
      toast(answer.data.replayed ? "Already saved as revision " + answer.data.revision + "." : "Saved. It now needs approval by someone else.");
      try { sessionStorage.removeItem(draftId); } catch { /* storage unavailable */ }
      app.dirty = false;
      if (root.isConnected) await structureView(actId, true);
    }, (text) => { saveStatus.textContent = text; });
  }, { class: "primary" });
  reason.addEventListener("input", () => { lastSave = null; reasonError.textContent = ""; remember(); });
  async function withBusy(work, fail) {
    if (busy) return;
    busy = true;
    const controls = [...root.querySelectorAll("button,select,textarea,input")].filter((c) => !c.disabled);
    for (const c of controls) c.disabled = true;
    try { await work(); } catch (error) { fail(error.message); }
    finally { busy = false; for (const c of controls) if (c.isConnected) c.disabled = false; drawButtons(); }
  }
  function drawButtons() { undo.disabled = !past.length; redo.disabled = !future.length; }
  // The followups changed, not the text: take the new comparison and keep the correction in hand.
  async function refresh() {
    const next = await api(path + "/structure");
    if (!next.ok || next.data.current.structure_sha256 !== current.structure_sha256 || next.data.current.text_sha256 !== current.text_sha256) {
      remember();
      app.dirty = false;
      return structureView(actId, true);
    }
    r = next;
    remember();
    if (changed() || r.data.stale) await lookNow(); else { issues = spread(r.data.issues); redraw(); }
    drawTasks();
    drawAside();
  }
  const readerPreview = el("a", { class: "link-button", target: "_blank", rel: "noopener", text: "Open reader preview ↗",
    title: "The text as the public site would show it, with the correction in hand." });
  // The preview tab asks for the correction in hand and is told of each change to it. It is passed
  // from tab to tab and never stored, so closing this screen puts the preview back to the saved text.
  const reader = new BroadcastChannel("oa-reading:" + actId);
  let watched = false, told = 0;
  async function tellReader() {
    if (!watched || !root.isConnected) return;
    const ticket = ++told;
    if (!changed()) return reader.postMessage({ unsaved: false });
    reader.postMessage({ unsaved: true });
    let answer;
    try { answer = await api(path + "/structure/reading", { method: "POST", body: { base: r.data.base, operations } }); }
    catch (error) { answer = { ok: false, data: { detail: error.message } }; }
    if (ticket !== told || !root.isConnected) return;
    reader.postMessage(answer.ok ? { unsaved: true, reading: answer.data } : { unsaved: true, problem: message(answer) });
  }
  function leaveReader() { if (watched) reader.postMessage({ unsaved: false }); reader.close(); }
  reader.addEventListener("message", (event) => {
    if (!event.data?.ask) return;
    if (!root.isConnected) return leaveReader();
    watched = true;
    tellReader();
  });
  addEventListener("pagehide", (event) => { if (!event.persisted && watched && root.isConnected) reader.postMessage({ unsaved: false }); });
  const actions = el("section", { class: "sr-actions card", "aria-label": "Save" },
    outcome, outcomeDetail,
    el("div", { class: "sr-save" },
      el("div", { class: "sr-reason" }, el("label", { for: "sr-reason", text: "Reason for the correction" }), reason,
        el("p", { id: "sr-reason-hint", class: "hint", text: "What the original page shows. Kept with the correction and shown to the approver." }), reasonError),
      el("p", { class: "sr-buttons" }, undo, redo, save, readerPreview)),
    saveStatus);

  // ── More corrections: for what the issue list did not foresee ───────────────────────────────────
  const more = el("details", { class: "sr-more card" }, el("summary", { text: "More corrections" }));
  const moreBody = el("div");
  more.append(moreBody);
  more.addEventListener("toggle", () => drawMore());
  function openMore(form) {
    more.open = true;
    drawMore();
    (moreBody.querySelector(`[data-form="${form}"] button:not([disabled]), [data-form="${form}"] select`) || more.querySelector("summary")).focus();
  }
  // Provisions a correction needs besides the selected one are taken from the selection too, one at a
  // time, rather than from lists: a list of every provision of a long Act is thousands of lines.
  const picks = {};
  function drawMore() {
    if (!more.open) return;
    const map = byLocator(), picked = map.get(sel.locator);
    const pickedName = picked ? structureNodeName(picked) : "nothing selected";
    const plain = (label, values) => { const select = el("select", {}, values.map((v) => el("option", { value: v, text: v }))); return [el("label", {}, label + " ", select), select]; };
    const group = (form, title, ...children) => el("fieldset", { class: "dated-group", "data-form": form }, el("legend", { text: title }), ...children);
    const slot = (key, label, allow = () => true) => {
      const node = map.get(picks[key]);
      if (!node) delete picks[key];
      return el("span", { class: "sr-slot" }, label + ": ", el("strong", { dir: "auto", text: node ? structureNodeName(node) : "not chosen" }), " ",
        button("Use the selected one", () => { picks[key] = sel.locator; drawMore(); moreBody.querySelector(`[data-slot="${key}"]`)?.focus(); },
          { "data-slot": key, "aria-label": label + ": use the selected provision", disabled: !picked || !allow(picked) }));
    };
    const [startLabel, startLevel] = plain("Level", STRUCTURE_LEVELS);
    const skips = el("input", { type: "checkbox" });
    const at = sel.start ?? lines[activeLine].start;
    const atLine = lines[lineAt(at)];
    // A line picked whole starts at its printed number or letter, past any opening quotation mark.
    const from = at === atLine.start ? atLine.start + enc.encode(atLine.text.match(/^[\s“‘«"']*/)[0]).length : at;
    const [kindLabel, kind] = plain("Level", STRUCTURE_LEVELS);
    const [asLabel, as] = plain("Mark as", ["quotation", "notice", "schedule", "opinion", "list"]);
    const hasEntries = shown.some((n) => n.kind === "contents_entry");
    moreBody.replaceChildren(
      el("p", { class: "muted", text: "Selected: " + pickedName + ". Select a provision in the structure, or a line in the reviewed words, then use it below." }),
      group("start", "Start a provision at the selected line",
        el("p", { class: "structure-words", dir: "auto", text: "Line: " + (atLine.text.slice(0, 120) || "(empty line)") }),
        el("p", {}, startLabel, " ", el("label", {}, skips, " The printed numbering skips a number here (sections only)"), " ",
          button("Start it here", () => change([...operations, startOp(from, startLevel.value, skips.checked && startLevel.value === "section")])))),
      group("merge", "Merge with the one before",
        el("p", {}, button("Merge " + pickedName + " into the one before", () => change([...operations, { merge_previous: sel.locator }]), { disabled: !picked }))),
      group("move", "Change level or parent",
        el("p", {}, slot("move", "Provision to move"), " ", slot("parent", "New parent"), " ", kindLabel, " ",
          button("Move it", () => change([...operations, { move: picks.move, parent: picks.parent, kind: kind.value }]), { disabled: !picks.move || !picks.parent }))),
      group("range", "Mark a range as something other than provisions",
        el("p", {}, slot("first", "First"), " ", slot("last", "Last"), " ", asLabel, " ",
          button("Mark the range", () => change([...operations, { scope: as.value, first: picks.first, last: picks.last }]), { disabled: !picks.first || !picks.last })),
        el("p", { class: "hint", text: "A marked range loses its separate provision addresses. Check every link the line above lists before saving." })),
      group("entry", "What a contents entry opens",
        hasEntries
          ? el("p", {}, slot("entry", "Contents entry", (n) => n.kind === "contents_entry"), " ", slot("target", "Opens", (n) => n.kind === "section"), " ",
              button("Relink the entry", () => change([...operations, { entry: picks.entry, target: picks.target }]), { disabled: !picks.entry || !picks.target }), " ",
              button("Remove the link", () => change([...operations, { unlink_entry: picks.entry }]), { disabled: !picks.entry }))
          : el("p", { class: "muted", text: "This text has no contents entry." })),
      el("p", {}, button("Go back to the machine's structure", () => change([]), { disabled: !operations.length })));
  }

  // ── Pages for preparation, and every task recorded ──────────────────────────────────────────────
  // Pages that hold two languages, or two instruments, cannot be put right by moving a boundary: they go
  // back to preparation, and the text cannot be approved again until someone else has checked them.
  const PREPARE = { mixed_language: "More than one language", mixed_instrument: "More than one instrument" };
  const TASK = { ...PREPARE, check_marker: "Printed marker referred", keep_marker: "Marker kept inside", resolve: "Closed" };
  const prepareTitle = el("summary");
  const prepareBody = el("div");
  const prepare = el("details", { class: "sr-more card" }, prepareTitle, prepareBody);
  // It names the page in view, until the reviewer chooses pages or starts to write: then it is theirs.
  function preparePage() {
    const picks = [...prepareBody.querySelectorAll("select[aria-label]")];
    if (!picks.length || prepareBody.dataset.theirs || prepareBody.querySelector("#sr-prepare-why").value.trim()) return;
    for (const pick of picks) pick.value = String(page || pageNumbers[0]);
  }
  const taskPages = (t) => (t.pages[0] === t.pages[1] ? "page " + t.pages[0] : "pages " + t.pages[0] + " to " + t.pages[1]);
  function drawTasks() {
    const all = r.data.followups, open = all.filter((t) => t.open);
    prepareTitle.textContent = "Preparation and tasks (" + open.length + " open)";
    const option = (value, text) => el("option", { value: String(value), text });
    const kind = el("select", { id: "sr-prepare-kind" }, Object.entries(PREPARE).map(([k, text]) => option(k, text)));
    const first = el("select", { "aria-label": "First page" }, pageNumbers.map((n) => option(n, "Page " + n)));
    const last = el("select", { "aria-label": "Last page" }, pageNumbers.map((n) => option(n, "Page " + n)));
    first.value = last.value = String(page || pageNumbers[0]);
    delete prepareBody.dataset.theirs;
    for (const pick of [first, last]) pick.addEventListener("change", () => { prepareBody.dataset.theirs = "1"; });
    first.addEventListener("change", () => { if (Number(last.value) < Number(first.value)) last.value = first.value; });
    last.addEventListener("change", () => { if (Number(last.value) < Number(first.value)) first.value = last.value; });
    const why = el("textarea", { id: "sr-prepare-why", rows: 2, maxlength: 1000, "aria-describedby": "sr-prepare-hint sr-prepare-error" });
    const error = el("p", { id: "sr-prepare-error", class: "field-error", role: "alert" });
    const send = button("Send to preparation", async () => {
      if (!why.value.trim()) { error.textContent = "Write what the original pages show first."; why.focus(); return; }
      await withBusy(async () => {
        error.textContent = await recordTask({ kind: kind.value, first: Number(first.value), last: Number(last.value) }, why.value);
        if (!error.textContent) prepareTitle.focus();
      }, (text) => { error.textContent = text; });
    });
    const row = (t) => {
      const mine = t.author.toLowerCase() === app.me.email.toLowerCase();
      const item = el("li", {}, pill(t.open ? "medium" : "low", t.open ? "Open" : "Recorded"), " ",
        el("strong", { text: TASK[t.kind] || t.kind }), ", ", taskPages(t), t.markers.length ? el("span", { dir: "auto", text: " · " + t.markers[0].snippet + (t.markers.length > 1 ? ` and ${t.markers.length - 1} more` : "") }) : null,
        el("br"), el("span", { dir: "auto", text: t.reason }), " ", el("span", { class: "muted small", text: "By " + operatorName(t.author) + "." }),
        t.source_stale ? el("span", { class: "muted small", text: " The pages changed since: check them as they now stand." }) : null);
      if (!t.open) return item;
      if (mine) { item.append(" ", el("span", { class: "muted small", text: "A different reviewer closes it." })); return item; }
      const close = button("Close after checking…", () => {
        const found = el("textarea", { rows: 2, maxlength: 1000 });
        const bad = el("p", { class: "field-error", role: "alert" });
        close.hidden = true;
        const form = el("div", { class: "sr-prepare" }, el("label", {}, "What you checked", found), bad, el("p", {},
          button("Close the task", async () => {
            if (!found.value.trim()) { bad.textContent = "Write what you checked first."; found.focus(); return; }
            await withBusy(async () => {
              bad.textContent = await recordTask({ kind: "resolve", revision: t.revision }, found.value);
              if (!bad.textContent) prepareTitle.focus();
            }, (text) => { bad.textContent = text; });
          }, { class: "primary" }), " ", button("Cancel", () => { form.remove(); close.hidden = false; close.focus(); })));
        item.append(form);
        found.focus();
      }, { class: "small", "aria-label": "Close after checking: " + TASK[t.kind] + ", " + taskPages(t) });
      item.append(" ", close);
      return item;
    };
    prepareBody.replaceChildren(
      el("div", { class: "sr-prepare", role: "group", "aria-label": "Send pages to preparation" },
        el("p", { id: "sr-prepare-hint", class: "hint", text: "For pages that hold more than one language or instrument. The public text stays as it is; the document cannot be approved again until a different reviewer has checked the pages and closed the task." }),
        el("p", {}, el("label", { for: "sr-prepare-kind", text: "What the pages hold " }), kind, " from ", first, " to ", last),
        el("label", { for: "sr-prepare-why", text: "What the original pages show" }), why, error, el("p", {}, send)),
      all.length ? el("ul", { class: "sr-tasks", "aria-label": "Tasks" }, [...open, ...all.filter((t) => !t.open)].map(row)) : el("p", { class: "muted", text: "No task is recorded for this document." }));
  }

  // ── Narrow screens: one panel at a time, the selection kept ─────────────────────────────────────
  const tabNames = { original: "Original", words: "Words", tree: "Structure" };
  const tabs = el("div", { class: "sr-tabs", role: "group", "aria-label": "Panel shown" }, Object.entries(tabNames).map(([key, text]) =>
    button(text, () => { panel = key; drawTabs(); syncAddress(); }, { "data-panel": key })));
  const panels = el("div", { class: "sr-panels" }, originalPanel, wordsPanel, treePanel);
  function drawTabs() {
    panels.dataset.panel = panel;
    for (const tab of tabs.children) tab.setAttribute("aria-pressed", String(tab.dataset.panel === panel));
  }

  function syncAddress() {
    const next = new URLSearchParams();
    if (issueId) next.set("issue", issueId);
    if (sel.locator && sel.picked) next.set("at", sel.locator);   // only a place the reviewer chose
    if (panel !== "words") next.set("panel", panel);
    const hash = `#/doc/${id}/structure` + (next.size ? "?" + next : "");
    if (hash !== location.hash && root.isConnected) history.replaceState(null, "", hash);
  }
  function redraw() {
    // The selection keeps its place in the words; what that place is called may have changed.
    if (sel.start !== null) {
      const here = shown.find((n) => n.kind !== "document" && n.start_byte === sel.start) || ownerOf(sel.start);
      sel.locator = here?.locator || null;
    }
    drawStarts(); drawTree(); drawIssue(false); drawOutcome(); drawMore(); drawButtons();
    setActiveLine(activeLine, false);
    markTree(false);
  }

  // ── A correction left unsaved in this tab ───────────────────────────────────────────────────────
  const draftBox = el("div");
  try {
    const draft = JSON.parse(sessionStorage.getItem(draftId));
    if (draft && (draftExpired(draft) || draft.scope !== r.data.draft_scope)) sessionStorage.removeItem(draftId);
    else if (draft && Array.isArray(draft.operations) && JSON.stringify(draft.operations) !== savedOps) {
      const same = draft.base === r.data.base;
      draftBox.append(el("div", { class: "sr-draft", role: "group", "aria-label": "Unsaved correction" },
        el("p", { text: same ? "You have a correction here that was not saved." : "You have an unsaved correction made before the text or its review state changed. It can be tried on the text as it now stands; check what it changes before saving." }),
        button(same ? "Bring it back" : "Try it on the current text", () => { reason.value = draft.reason || ""; draftBox.replaceChildren(); change(draft.operations); issueTitle.focus(); }),
        button("Discard it", () => { try { sessionStorage.removeItem(draftId); } catch { /* storage unavailable */ } draftBox.replaceChildren(); app.dirty = false; issueTitle.focus(); })));
    }
  } catch { /* No valid draft in this session. */ }

  const root = el("div", { class: "sr", "data-structure-work": workId, "data-structure-doc": actId },
    head, announce, draftBox,
    r.data.stale ? el("div", { class: "sr-draft", role: "alert" },
      el("p", { text: "The text or the rules changed after this correction was saved. " + (r.data.lost
        ? r.data.lost + (r.data.lost === 1 ? " of its changes was made at words that are" : " of its changes were made at words that are") + " no longer there and is left out: make it again if it is still needed. Then save."
        : "If it is still right, save it again.") }),
      button("Check and save it again", () => { actions.scrollIntoView({ block: "center" }); outcome.focus({ preventScroll: true }); }, { class: "primary" }),
      r.data.operations.length ? button("Start again from the machine's structure", async () => { await change([]); issueTitle.focus(); }) : null) : null,
    issueBar, tabs, panels, actions, more, prepare,
    el("details", { class: "sr-keys" }, el("summary", { text: "Keys" }),
      el("p", { text: "In the reviewed words: Up and Down move a line, Page Up and Page Down move twelve, Enter selects the provision. In the structure: arrows move and open, Home and End jump. In either: ] goes to the next issue and [ to the one before. Every action also has a button." })));
  main(root);
  readerPreview.href = `/preview/${id}/reading`;
  setZoom(100);
  drawTabs();
  redraw();
  drawTasks();
  drawAside();
  if (r.data.stale) {
    // The reviewer's own words come back with the correction: it is the same one.
    if (!reason.value) reason.value = r.data.reason;
    lookNow();
  }
  const wanted = query.get("at");
  // An address may name one of several shown together.
  const among = issues.find((i) => i.members.some((m) => m.id === issueId));
  if (among) { each.add(issueId); issues = spread(asked); }
  if (issueId && !issues.some((i) => i.id === issueId)) issueId = null;   // an address from before a save
  // Come from a page: its first issue, or the page itself where it has none.
  const from = Number(query.get("page")), here = from && issues.find((i) => i.page === from || i.members.some((m) => m.page === from));
  if (here) issueId = here.id;
  drawIssue(true);
  if (wanted && byLocator().has(wanted)) selectNode(wanted, "address");
  else if (!issueNow()) { setActiveLine(0, false); showPage(pageNumbers[0]); }
  if (from && !here) {
    const unit = r.data.units.find((u) => u.page === from);
    if (unit) setActiveLine(lineAt(unit.start), true);
    showPage(from);
  }
  if (focusIssue) issueTitle.focus();
}
