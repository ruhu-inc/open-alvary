// Structured document surface for the review workbench.
//
// The page is edited in place, laid out as printed: each unit (heading, paragraph, list item) is
// a block with its words and, beside it, its margin notes; section and paragraph numbers the
// readers supplied are small chips; tables are rows of editable cells. The schema allows only
// these shapes, so editing can change words and structure but never produce something the
// corpus cannot hold. Flags are highlights that stay attached to their words as the text changes.

import { Fragment, Slice } from "prosemirror-model";
import { EditorState, Plugin, PluginKey, Selection, TextSelection } from "prosemirror-state";
import { EditorView, Decoration, DecorationSet } from "prosemirror-view";
import { keymap } from "prosemirror-keymap";
import { baseKeymap, chainCommands } from "prosemirror-commands";
import { history, undo, redo, closeHistory } from "prosemirror-history";
import { Step, StepResult } from "prosemirror-transform";
import { tableEditing, isInTable, CellSelection } from "prosemirror-tables";
import { schema, derivedDepth, unitLead, rankOf, isRank, ALIGNMENTS, KINDS, formatted, wordsAndMarks } from "./schema.js";
import * as tables from "./tables.js";
import { unitsFromHTML, unitsFromText } from "./paste.js";
import { itemStarts, describesPicture } from "./hints.js";
import { findPlugin, findKey, findNext, findStatus, replaceOne, replaceAll } from "./find.js";

export { schema };
export { CELL_STATE_LABELS } from "./schema.js";
export { tableLayout } from "./tables.js";
export { unitsFromHTML, unitsFromText } from "./paste.js";

const N = schema.nodes;

// A section number hangs in the margin, so its words (and their next lines) form one column
// starting at "(1)": the class says how wide the number is. The number may be a chip or words.
export const SECTION_LEAD = /^\d{1,3}[A-Z]?\.\s+/;

export function hangClass(kind, marker) {
  if (kind === "heading" || !marker || derivedDepth(marker) !== 0) return "";
  return `hang hang-${Math.min(Math.max(marker.trim().length, 2), 5)}`;
}

function hangDecorations(doc) {
  const decorations = [];
  doc.forEach((node, pos) => {
    if (node.type !== N.unit) return;
    const body = node.firstChild;
    const first = body.firstChild;
    const start = pos + 2;
    let lead = null;
    let end = start;
    if (first && first.type === N.marker) {
      [lead, end] = [first.attrs.value, start + 1];
    } else if (first && first.isText) {
      const match = SECTION_LEAD.exec(first.text);
      if (match) [lead, end] = [match[0].trim(), start + match[0].length];
    }
    const cls = hangClass(node.attrs.kind, lead);
    if (!cls) return;
    decorations.push(Decoration.node(pos + 1, pos + 1 + body.nodeSize, { class: cls }));
    decorations.push(first.type === N.marker ? Decoration.node(start, end, { class: "lead" }) : Decoration.inline(start, end, { class: "lead" }));
  });
  return DecorationSet.create(doc, decorations);
}

const hangPlugin = new Plugin({ props: { decorations: (state) => hangDecorations(state.doc) } });
const text = (value) => (value ? [schema.text(value)] : []);

// --- units <-> document ---------------------------------------------------------------------------

// One stored unit -> its node. `notes` hears about anything that could not be shown as stored.
export function unitNode(unit, notes = []) {
  if (unit.kind === "table") return tables.tableNode(unit, notes);
  const inline = [];
  if (unit.marker) inline.push(N.marker.create({ value: unit.marker, source: unit.marker_source || null }));
  inline.push(...formatted(unit.text || "", unit.marks));
  const noteNodes = (unit.notes || []).map((note) => N.note.create(null, text(note)));
  const align = ALIGNMENTS.includes(unit.align) ? unit.align : null;
  const kind = KINDS.includes(unit.kind) ? unit.kind : "paragraph";
  const attrs = { kind, level: Number.isInteger(unit.level) ? unit.level : null, align, rank: rankOf(kind, unit.rank) };
  return N.unit.create(attrs, [N.body.create(null, inline), ...noteNodes]);
}

export function toDoc(units, notes = []) {
  const blocks = units.map((unit) => unitNode(unit, notes));
  return N.doc.create(null, blocks.length ? blocks : [N.unit.create(null, [N.body.create()])]);
}

export function fromDoc(doc) {
  const units = [];
  doc.forEach((block) => {
    if (block.type === N.table_unit) {
      units.push(tables.tableUnit(block));
      return;
    }
    const body = block.firstChild;
    let marker = null;
    body.forEach((child) => { if (child.type === N.marker && !marker) marker = child.attrs; });
    const { words, ranges } = wordsAndMarks(body);
    const lead = words.length - words.trimStart().length;
    const trimmed = words.trim();
    const unit = { kind: block.attrs.kind, text: trimmed };
    const rank = rankOf(block.attrs.kind, block.attrs.rank);
    if (rank) unit.rank = rank;
    const marks = ranges
      .map((r) => ({ type: r.type, start: Math.max(0, r.start - lead), end: Math.min(trimmed.length, r.end - lead) }))
      .filter((r) => r.start < r.end);
    if (marks.length) unit.marks = marks;
    if (marker && marker.value) { unit.marker = marker.value; if (marker.source) unit.marker_source = marker.source; }
    const notes = [];
    block.forEach((child, _, index) => { if (index > 0 && child.textContent.trim()) notes.push(child.textContent.trim()); });
    if (notes.length) unit.notes = notes;
    if (Number.isInteger(block.attrs.level)) unit.level = block.attrs.level;
    if (block.attrs.align) unit.align = block.attrs.align;
    units.push(unit);
  });
  return units;
}

// --- flags as decorations ----------------------------------------------------------------------------

// Match ingestion.compare.TOKEN (Python str.isspace). JavaScript \s
// misses NEXT LINE and the four information separators, and splits at
// U+FEFF. Even one different boundary can point a flag at the wrong word.
const whitespace = /[\p{White_Space}\u001c-\u001f]/u;
const wordBefore = node => Boolean(node?.text && !whitespace.test(node.text.slice(-1)));
const wordAfter = node => Boolean(node?.text && !whitespace.test(node.text[0]));
// Mirror ingestion.layout_parser.MARKER. A short word replacing a
// number could belong to the body, so leave it for manual review.
const printedMarker = /^(?:\p{Nd}{1,3}[A-Z]?\.|\([a-z]{1,2}\)|\([ivxl]{1,6}\)|\(\p{Nd}{1,3}[A-Z]?\)|\p{Nd}{1,3}[A-Z]?\.[—–-]+\(\p{Nd}{1,3}[A-Z]?\))$/u;
const singleMarker = words => Boolean(words && words.length <= 12 && printedMarker.test(words));
const tokens = value => [...String(value || "").matchAll(/[^\p{White_Space}\u001c-\u001f]+/gu)]
  .map(m => ({ word: m[0], start: m.index, end: m.index + m[0].length }));

function matchesPrimary(doc, from, to, primary) {
  // Insertions at the edges of an inline decoration stay outside it. A match
  // must still cover whole tokens, even across text nodes with different marks.
  const start = doc.resolve(from), end = doc.resolve(to);
  // textBetween skips inline atoms, e.g. a number dragged into the word.
  const text = doc.textBetween(from, to);
  return start.sameParent(end) && text.length === to - from &&
    !(start.nodeBefore?.type === N.marker && start.parentOffset !== 1) && end.nodeAfter?.type !== N.marker &&
    !wordBefore(start.nodeBefore) && !wordAfter(end.nodeAfter) &&
    text.replace(/[\p{White_Space}\u001c-\u001f]+/gu, " ") === primary;
}

function sameUnit(a, b) {
  if (!a || !b || a.kind !== b.kind) return false;
  if (a.kind === "table") return JSON.stringify(a.rows) === JSON.stringify(b.rows) && (a.caption || "") === (b.caption || "");
  return a.text === b.text && (a.marker || "") === (b.marker || "") && JSON.stringify(a.notes || []) === JSON.stringify(b.notes || []);
}

// Machine page tokens, in the server's order: number and text, then notes; tables: caption, cells.
function tokenMap(units) {
  const map = [];
  units.forEach((unit, u) => {
    if (unit.kind === "table") {
      tokens(unit.caption).forEach((t) => map.push({ u, field: "caption", ...t }));
      unit.rows.forEach((row, r) => row.forEach((cell, c) => tokens(cell).forEach((t) => map.push({ u, field: `cell:${r}:${c}`, ...t }))));
      return;
    }
    tokens(unit.marker).forEach((t) => map.push({ u, field: "marker", ...t }));
    tokens(unit.text).forEach((t) => map.push({ u, field: "text", ...t }));
    (unit.notes || []).forEach((note, n) => tokens(note).forEach((t) => map.push({ u, field: `note:${n}`, ...t })));
  });
  return map;
}

// Document position where a unit's text, or one of its margin notes, starts.
function fieldStart(doc, u, field) {
  if (u >= doc.childCount) return null;
  let pos = 0;
  for (let i = 0; i < u; i++) pos += doc.child(i).nodeSize;
  const block = doc.child(u);
  if (block.type !== N.unit) return null;
  const body = block.firstChild;
  if (field === "text") {
    const chip = body.firstChild && body.firstChild.type === N.marker ? 1 : 0;
    return pos + 2 + chip; // unit open, body open, then the number chip if any
  }
  const note = Number(field.split(":")[1]); // note n is child n + 1
  if (!(note + 1 < block.childCount)) return null;
  let inner = pos + 1 + body.nodeSize;
  for (let i = 1; i <= note; i++) inner += block.child(i).nodeSize;
  return inner + 1;
}

function unitStart(doc, u) {
  let pos = 0;
  for (let i = 0; i < u; i++) pos += doc.child(i).nodeSize;
  return pos;
}

function caret(flag, title, symbol) {
  return () => {
    const mark = document.createElement("span");
    mark.className = `gap ${flag.severity}`;
    mark.title = title;
    mark.dataset.flag = flag.id;
    mark.textContent = symbol;
    return mark;
  };
}

// ingestion.compare.key folds compatibility characters before ignoring filler.
// Positions on either side of a dot leader are one comparison boundary even
// though the original token and its spelling must stay in the editor.
function comparisonPositions(map) {
  const positions = [0];
  for (const { word } of map) {
    const filler = /^[.…_·•]+$/.test(word.normalize("NFKC"));
    positions.push(positions[positions.length - 1] + (filler ? 0 : 1));
  }
  return positions;
}

// The comparison splits a span when the set of disagreeing readers changes.
// A reader spanning that split has its replacement on the first flag and an
// empty string on the next. Neither is a standalone choice. Check the whole
// page, including resolved and hidden flags, before drawing the visible ones.
function splitReadings(flags, positions) {
  const blocked = new Map(), previous = new Map();
  const spans = flags.filter(f => !f.compare && f.kind !== "marker_conflict" && f.tokens[0] < f.tokens[1]);
  for (const flag of spans.sort((a, b) => a.tokens[0] - b.tokens[0])) {
    for (const reader of Object.keys(flag.checks || {})) {
      const last = previous.get(reader);
      if (last && positions[last.tokens[1]] >= positions[flag.tokens[0]]) {
        for (const part of [last, flag]) {
          if (!blocked.has(part)) blocked.set(part, new Set());
          blocked.get(part).add(reader);
        }
      }
      previous.set(reader, flag);
    }
  }
  return blocked;
}

// ingestion.compare.LOOK_ALIKES, and the letters that also pass for a Roman
// number. For comparisons only: neither the source reading nor the characters
// saved by the reviewer are rewritten.
const lookAlikes = new Map([..."ΑΒΕΖΗΙΚΜΝΟΡΤΥΧοΑВЕКМНОРСТХаеорсухІіνιѵ"]
  .map((letter, i) => [letter, "ABEZHIKMNOPTYXoABEKMHOPCTXaeopcyxIiviv"[i]]));

// One spelling for every printed form of a number: "2A.", "(c)" and "2.-(1)"
// for a number in two parts. Characters, digits, letter case, dashes and the
// spaces or filler within a number are all typography here. A number printed straight
// against its body, "(1)Requests", becomes a word of its own.
const numeral = "\\d{1,3}[a-z]?", letters = "[a-z]{1,2}|[ivxl]{1,6}";
const numberParts = new RegExp(`\\(\\s*(${numeral}|${letters})\\s*\\)|\\b${numeral}\\s*\\.`, "giu");
const numberJoin = new RegExp(`(?<![^ ])(${numeral}\\.)[ .…_·•\\p{Pd}\\u2212]*(?=\\(${numeral}\\))`, "gu");
const numberAgainstBody = new RegExp(
  `(?<![^ ])((?:${numeral}\\.-)?\\((?:${numeral}|${letters})\\))(?=[^ ,.;:)\\]\\p{Pd}\\u2212])` +
  `|(?<![^ ])(${numeral}\\.)(?=\\p{L})` +
  `|^((?:${numeral}\\.-)?\\((?:${numeral}|${letters})\\))(?=[^ ])`, "gu");
const numberKey = new RegExp(`^(?:${numeral}\\.|\\((?:${numeral}|${letters})\\)|${numeral}\\.-\\(${numeral}\\))$`, "u");

function markerKey(value) {
  return value.normalize("NFKC").replace(/\p{Cf}/gu, "")
    .replace(/[₦₩]/gu, "N").replace(/[\p{Script=Greek}\p{Script=Cyrillic}]/gu, letter => lookAlikes.get(letter) || letter)
    .replace(/\p{Nd}/gu, digit => {
      // Decimal digits occur in consecutive sets of ten, including adjacent sets.
      const code = digit.codePointAt(0);
      let start = code;
      while (/\p{Nd}/u.test(String.fromCodePoint(start - 1))) start--;
      return String((code - start) % 10);
    })
    .replace(/[\p{White_Space}\u001c-\u001f]+/gu, " ")
    .replace(numberParts, part => part.toLowerCase().replaceAll(" ", ""))
    .replace(numberJoin, "$1-")
    .replace(numberAgainstBody, "$& ");
}

// Reconciliation can move just one part of 2. (1). Reserve both components
// as well as the whole, even when the full number is printed with a dash.
function markerKeys(word) {
  return numberKey.test(word) && word.includes("-") ? [word, ...word.split("-")] : [word];
}

// The number and the start of its body can form a single printed marker.
// Keep notes and different items separate. Count occurrences so an isolated
// chip can still change spelling without taking another item's number.
function numberInventory(units) {
  const counts = new Map();
  for (const unit of units) {
    if (unit.kind === "table") continue;
    const line = [unit.marker, unit.text].filter(Boolean).join(" ");
    [line, ...(unit.notes || [])].forEach((field, index) => {
      if (!field) return;
      for (const { word, start } of tokens(markerKey(field))) {
        if (!(index === 0 && unit.marker && start === 0) && !numberKey.test(word)) continue;
        for (const key of markerKeys(word)) counts.set(key, (counts.get(key) || 0) + 1);
      }
    });
  }
  return counts;
}

function liveAmount(doc, from, spec, words) {
  if (!spec.amount || !/^\p{Nd}+$/u.test(words)) return false;
  const pos = doc.resolve(from);
  return pos.parent.type === N.body && pos.node(-1).attrs.kind !== "heading";
}

function possibleNumber(words) {
  // Ingestion treats c) and iii) as number-like even with a lost opening
  // parenthesis. OCR may also split the brackets or lose the closing one, or
  // leave dot leaders, a bullet or a dash against the number. Letters after an
  // apostrophe, or ending a hyphenated word or sentence ("co-op."), are not numbers.
  const reading = markerKey(words).replace(/(?<![^ ])[._·•]+/gu, "").trim();
  return /\p{N}/u.test(words) || /\p{N}/u.test(reading) ||
    /^(?:[a-z]|[ivxl]{1,6})$|\(\s*[a-z]|(?<![\p{L}\p{N}]|\p{L}['’])(?:[a-z]{1,2}|[ivxl]{1,6})\s*\)|(?<![\p{L}\p{N}]|\p{L}['’\/\p{Pd}])(?:[a-z]{1,2}|[ivxl]{1,6})\s*\./iu.test(reading);
}

function gapSpec(doc, at, spec) {
  const { parent, parentOffset } = doc.resolve(at);
  return { ...spec, side: -1, parent, parentOffset };
}

export function initialDecorations(doc, flags, machineUnits, units, visible = () => true) {
  const map = tokenMap(machineUnits);
  const positions = comparisonPositions(map);
  const blocked = splitReadings(flags, positions);
  const conflicts = flags.filter(f => f.kind === "marker_conflict");
  // restore_markers can associate a number with an item even when the
  // check placed it before a heading or margin note. The comparison gives
  // no reliable offset for that number. Reserve each disputed token for
  // the dedicated chip action, wherever the check reading put it.
  const disputed = new Set();
  for (const conflict of conflicts) {
    for (const number of Object.values(conflict.checks || {})) {
      if (!number) continue;
      disputed.add(markerKey(number));
      for (const { word } of tokens(markerKey(number))) {
        for (const key of markerKeys(word)) disputed.add(key);
      }
    }
  }
  const occupied = numberInventory(machineUnits);
  const displaced = ({ word }) => {
    return tokens(markerKey(word)).some(({ word: key }) => disputed.has(key) || occupied.has(key) || numberKey.test(key));
  };
  // The same dropped number may be in an insertion, the previous paragraph's
  // last replacement, or this item's first replacement. Only the number chip
  // can supply it. Keep both sides protected even after resolving the conflict.
  const numberAt = new Set();
  if (conflicts.length) map.forEach(({ u }, index) => {
    if (map[index - 1]?.u !== u && conflicts.some(f => machineUnits[u].text?.startsWith(f.primary)))
      numberAt.add(positions[index]);
  });
  const decorations = [];
  for (const flag of flags) {
    if (!visible(flag)) continue;
    const spec = { flag: flag.id, severity: flag.severity, kind: flag.kind, blocked: blocked.get(flag), occupied };
    if (flag.kind === "marker_conflict") {
      // The check readings disagree on a number the main reading dropped: mark where it belongs.
      const matches = machineUnits.filter(unit => unit.kind !== "table" && unit.text?.startsWith(flag.primary));
      if (matches.length !== 1) continue;
      const u = machineUnits.indexOf(matches[0]);
      if (sameUnit(matches[0], units[u]) && !units[u].marker && u < doc.childCount && doc.child(u).type === N.unit) {
        const at = unitStart(doc, u) + 2;
        decorations.push(Decoration.widget(at, caret(flag, "The check readings give different numbers here", "#?"), gapSpec(doc, at, spec)));
      }
      continue;
    }
    const [from, to] = flag.tokens;
    if (numberAt.has(positions[from]) || numberAt.has(positions[to])) continue;
    if (from === to && flag.kind !== "missing_from_primary") continue;
    const anchor = from < map.length ? map[from] : map[map.length - 1];
    if (!anchor || anchor.field.startsWith("cell") || anchor.field === "caption") continue;
    if (from !== to && (!map[from] || to <= from || to > map.length)) continue;
    if (!sameUnit(machineUnits[anchor.u], units[anchor.u])) continue; // edited since: listed, not highlighted
    if (anchor.field === "marker") {
      // A number is a separate node. Never use it as the replacement range
      // for a gap or for a disagreement that includes the following words.
      const at = unitStart(doc, anchor.u) + 2;
      if (flag.kind === "moved") continue;
      spec.disputed = disputed;
      const chip = doc.nodeAt(at);
      if (chip?.type !== N.marker || to !== from + 1 || chip.attrs.value !== flag.primary) continue;
      decorations.push(Decoration.node(at, at + 1, { class: `flag ${flag.severity}`, "data-flag": flag.id },
        { ...spec, marker: true, primary: flag.primary }));
      continue;
    }
    // The intact markers may be in another flag entirely, e.g. "Margin 1."
    // versus "3 . Margin". Preserve simple amount corrections in the body.
    spec.checkNumbers = Boolean(disputed.size || occupied.size);
    spec.amount = anchor.field === "text" && machineUnits[anchor.u].kind !== "heading" &&
      /^\p{Nd}+$/u.test(flag.primary);
    if (spec.checkNumbers) {
      // A check can place the same list number inside a heading or note.
      // Other readers may lose its punctuation, so guessing which of their
      // tokens are numbers is unsafe. Allow only a separate check that reads
      // exactly the prose the numbered checks agree on, e.g. "New" alongside
      // "New 1." and "New 2.". Never insert a fragment of a check.
      const numbered = Object.values(flag.checks || {}).map(tokens).filter(parts => parts.some(displaced));
      if (numbered.length) {
        if (flag.kind === "missing_from_primary") continue;
        const prose = numbered.map(parts => parts.filter(t => !displaced(t)).map(t => t.word).join(" "));
        if (!prose[0] || prose.some(words => words !== prose[0])) continue;
        spec.wording = prose[0];
      }
    }
    const start = fieldStart(doc, anchor.u, anchor.field);
    if (start === null) continue;
    if (from === to || flag.kind === "missing_from_primary") {
      // Past the last word: at the end of that word's own field (a margin note's, say), never past the
      // document (findings 2026-11-16, item 26).
      const at = Math.min(doc.content.size, from < map.length ? start + anchor.start : start + map[map.length - 1].end);
      decorations.push(Decoration.widget(at, caret(flag, "Words only the check readings have here", "⁁"), gapSpec(doc, at, spec)));
      continue;
    }
    // A flag that runs into the next unit is highlighted where it starts; the pop-up shows it all.
    let last = from;
    while (last + 1 < to && map[last + 1] && map[last + 1].u === anchor.u && map[last + 1].field === anchor.field) last++;
    let left = start + map[from].start, right = start + map[last].end;
    spec.partial = last + 1 < to;
    if (!spec.partial && ["differs", "only_in_primary", "moved"].includes(flag.kind)) {
      spec.primary = flag.primary;
      if (!matchesPrimary(doc, left, right, flag.primary)) {
        // Some older flags count the printed paragraph number differently. Only
        // recover a single adjacent, unambiguous word in the very same field.
        if (to !== from + 1) continue;
        const matches = map.filter(t => t.u === anchor.u && t.field === anchor.field && t.word === flag.primary);
        if (matches.length !== 1 || (matches[0] !== map[from - 1] && matches[0] !== map[to])) continue;
        left = start + matches[0].start;
        right = start + matches[0].end;
        if (!matchesPrimary(doc, left, right, flag.primary)) continue;
      }
    }
    decorations.push(Decoration.inline(left, right, { class: `flag ${flag.severity}`, "data-flag": flag.id }, spec));
  }
  return DecorationSet.create(doc, decorations);
}

const flagKey = new PluginKey("flags");

// ProseMirror history inverts steps, not transaction metadata. A manual
// decision is its own undo event, including when editing removed the highlight.
// For a suggested reading, record the decision before the replacement so Undo
// restores the words first. Only the resulting decisions go into drafts.
class ReadingDecision extends Step {
  constructor(id, range, resolution, reopen = false) {
    super();
    this.id = id;
    this.range = range;
    this.resolution = resolution;
    this.reopen = reopen;
  }
  apply(doc) { return StepResult.ok(doc); }
  invert() { return new ReadingDecision(this.id, this.range, this.resolution, !this.reopen); }
  map(mapping) {
    return new ReadingDecision(this.id, this.range?.map(mapping, 0, 0), this.resolution, this.reopen);
  }
}

export function readingChanges(tr) {
  return tr.steps.filter(step => step instanceof ReadingDecision).map(step => ({
    id: step.id, resolution: step.reopen ? null : step.resolution,
  }));
}

export function flagPlugin(flags, machineUnits, units, onFlagClick, visible) {
  return new Plugin({
    key: flagKey,
    state: {
      init: (_, state) => initialDecorations(state.doc, flags, machineUnits, units, visible),
      apply(tr, value) {
        let set = value.map(tr.mapping, tr.doc);
        tr.steps.forEach((step, i) => {
          if (!(step instanceof ReadingDecision)) return;
          set = set.remove(set.find(undefined, undefined, spec => spec.flag === step.id));
          if (step.reopen && step.range) {
            const range = step.range.map(tr.mapping.slice(i + 1), 0, 0);
            if (range) set = set.add(tr.doc, [range]);
          }
        });
        return set;
      },
    },
    appendTransaction(transactions, _, state) {
      // Keep subsequent typing out of the reading's undo event.
      if (transactions.some(tr => tr.steps.some(step => step instanceof ReadingDecision)))
        return closeHistory(state.tr);
    },
    props: {
      decorations: (state) => flagKey.getState(state),
      handleClickOn(view, pos, node, nodePos, event) {
        const target = event.target.closest("[data-flag]");
        if (target) { onFlagClick(target.dataset.flag, target.getBoundingClientRect()); return false; }
        return false;
      },
    },
  });
}

function flagRange(state, id) {
  return flagKey.getState(state).find(undefined, undefined, spec => spec.flag === id)[0];
}

export function resolutionTransaction(state, ids, resolution) {
  const tr = closeHistory(state.tr);
  for (const id of ids) tr.step(new ReadingDecision(id, flagRange(state, id), resolution));
  return tr;
}

function applicable(state, range, words, reader) {
  if (!range || range.spec.partial) return false;
  const { spec, from, to } = range;
  if (spec.blocked && (reader == null || spec.blocked.has(reader))) return false;
  if (spec.wording && words !== spec.wording) return false;
  if (spec.marker || spec.kind === "marker_conflict") {
    // Recheck the live document as well: a different choice, or a manual
    // edit since this flag was drawn, may already have supplied the number.
    if (!singleMarker(words)) return false;
    const key = markerKey(words);
    const own = spec.marker && markerKey(spec.primary) === key ? 1 : 0;
    const taken = counts => (counts.get(key) || 0) > own;
    if (spec.disputed?.has(key) || taken(spec.occupied) || taken(numberInventory(fromDoc(state.doc)))) return false;
  } else if (words && !liveAmount(state.doc, from, spec, words) && possibleNumber(words)) {
    if (spec.checkNumbers || numberInventory(fromDoc(state.doc)).size) return false;
  }
  if (spec.parent) {
    // A widget stays at its mapped position even if somebody has filled the gap.
    const pos = state.doc.resolve(from);
    if (from !== to || pos.parentOffset !== spec.parentOffset || !pos.parent.eq(spec.parent)) return false;
    return Boolean(words);
  }
  if (spec.marker) {
    const chip = state.doc.nodeAt(from);
    return state.doc.resolve(from).parentOffset === 0 && chip?.type === N.marker && chip.attrs.value === spec.primary;
  }
  return Boolean(spec.primary && matchesPrimary(state.doc, from, to, spec.primary));
}

export function readingTransaction(state, id, words, reader) {
  const range = flagRange(state, id);
  // The text may have changed since the flag was drawn or the card opened.
  if (!applicable(state, range, words, reader)) return null;
  const tr = resolutionTransaction(state, [id], { decision: "use_check", reader, note: "" });
  if (range.spec.kind === "marker_conflict") {
    tr.insert(range.from, N.marker.create({ value: words, source: null }));
  } else if (range.spec.marker && words) {
    tr.replaceWith(range.from, range.to, N.marker.create({ value: words, source: null }));
  } else if (range.from === range.to) {
    const { nodeBefore, nodeAfter } = state.doc.resolve(range.from);
    const before = wordBefore(nodeBefore) ? " " : "";
    const after = wordAfter(nodeAfter) ? " " : "";
    tr.insertText(before + words + after, range.from);
  } else if (words) tr.insertText(words, range.from, range.to);
  else tr.delete(range.from, range.to);
  return tr;
}

// --- structure commands ---------------------------------------------------------------------------

function unitAt($pos) {
  for (let depth = $pos.depth; depth > 0; depth--) {
    const node = $pos.node(depth);
    if (node.type === N.unit || node.type === N.table_unit) return { node, depth, pos: $pos.before(depth) };
  }
  return null;
}

// Enter in a unit's words: the rest of the words become a new unit of the same kind and level. At
// the very start of the words, an empty unit opens above instead (a heading of the same rank), so
// the margin notes stay put.
// Enter in a unit's words: splits into a new unit (a heading starts a paragraph); at the very start
// of non-empty words, opens an empty unit above. Works for both cursor and selected text inside the
// same body; margin notes stay put and body text is never turned into a margin note.
function splitUnit(state, dispatch) {
  const { $from, $to, empty } = state.selection;
  if ($from.parent.type !== N.body || (!empty && $to.parent !== $from.parent)) return false;
  const unit = unitAt($from);
  if (dispatch) {
    const { kind, level, rank } = unit.node.attrs;
    if (empty && $from.parentOffset === 0 && $from.parent.content.size) {
      const tr = state.tr.insert(unit.pos, N.unit.create({ kind, level, rank }, [N.body.create()]));
      dispatch(tr.scrollIntoView());
      return true;
    }
    const rest = $to.parent.content.cut($to.parentOffset);
    const after = unit.pos + unit.node.nodeSize;
    const tr = state.tr.delete($from.pos, $to.end());
    const fresh = N.unit.create({ kind: kind === "heading" ? "paragraph" : kind, level }, [N.body.create(null, trimStart(rest))]);
    const at = tr.mapping.map(after);
    tr.insert(at, fresh);
    tr.setSelection(TextSelection.create(tr.doc, at + 2));
    dispatch(tr.scrollIntoView());
  }
  return true;
}

function trimStart(fragment) {
  const first = fragment.firstChild;
  if (first && first.isText && /^\s/.test(first.text)) {
    const trimmed = first.text.replace(/^\s+/, "");
    return trimmed ? fragment.replaceChild(0, schema.text(trimmed, first.marks)) : fragment.cut(first.nodeSize);
  }
  return fragment;
}

function trimEnd(fragment) {
  const last = fragment.lastChild;
  if (last && last.isText && /\s$/.test(last.text)) {
    const trimmed = last.text.replace(/\s+$/, "");
    return trimmed ? fragment.replaceChild(fragment.childCount - 1, schema.text(trimmed, last.marks)) : fragment.cut(0, fragment.size - last.nodeSize);
  }
  return fragment;
}

// A unit's line as the page has it, a number chip as its number, with the document position of each letter.
function bodyLine(body, start) {
  let line = "";
  const at = [];
  body.forEach((child, offset) => {
    const words = child.isText ? child.text : child.type === N.marker ? `${child.attrs.value} ` : "";
    for (let i = 0; i < words.length; i++) at.push(start + offset + (child.isText ? i : i ? 1 : 0));
    line += words;
  });
  return { line, at };
}

const listLike = (unit) => unit.type === N.unit && unit.attrs.kind !== "heading";
const joinedIn = (unit) => (listLike(unit) ? itemStarts(bodyLine(unit.firstChild, 0).line) : []);

// Gives each item of a list read as one paragraph its own line, as one step to undo. `all`: on the whole
// page, else in the units selected. Words, formatting and highlighted flags stay; margin notes stay beside
// the first line, as with Enter.
export const splitItems = (all) => (state, dispatch) => {
  const { from, to } = state.selection, found = [];
  state.doc.forEach((unit, pos) => {
    if (!all && (pos + unit.nodeSize <= from || pos > to)) return;
    const starts = joinedIn(unit);
    if (starts.length) found.push({ unit, pos, starts });
  });
  if (!found.length) return false;
  if (dispatch) {
    const tr = state.tr;
    for (const { unit, pos, starts } of found.reverse()) {
      const body = unit.firstChild, { line, at } = bodyLine(body, pos + 2), end = pos + 1 + body.nodeSize;
      const notes = notesOf(unit);
      if (notes.length) tr.delete(end, pos + unit.nodeSize - 1);
      for (const start of starts.slice().reverse()) {
        let space = start.at;
        while (space && /\s/.test(line[space - 1])) space--;
        const cut = at[space], item = at[start.at];
        if (cut < item) tr.delete(cut, item);
        const attrs = { ...unit.attrs, level: start.outer ? unit.attrs.level : null };
        tr.split(cut, 2, [{ type: N.unit, attrs }, { type: N.body }]);
      }
      if (notes.length) tr.insert(pos + tr.doc.nodeAt(pos).nodeSize - 1, notes);
    }
    dispatch(tr.scrollIntoView());
  }
  return true;
};

// What the page still has of the two faults: how many joined lists, and which units describe a picture.
export function pageHints(doc) {
  let lists = 0;
  const pictures = [];
  doc.forEach((unit, pos, index) => {
    if (unit.type !== N.unit) return;
    if (joinedIn(unit).length) lists++;
    if (describesPicture(unit.firstChild.textContent)) pictures.push({ index, words: unit.firstChild.textContent });
  });
  return { lists, pictures };
}

// Takes a unit off the page; the last one is left empty, as a page always has one.
export const removeUnit = (index) => (state, dispatch) => {
  if (index < 0 || index >= state.doc.childCount) return false;
  const pos = unitStart(state.doc, index), size = state.doc.child(index).nodeSize;
  if (dispatch) {
    const tr = state.tr;
    if (state.doc.childCount === 1) tr.replaceWith(pos, pos + size, N.unit.create(null, [N.body.create()]));
    else tr.delete(pos, pos + size);
    dispatch(tr.scrollIntoView());
  }
  return true;
};

// Enter in a margin note: a new note for the same unit.
function splitNote(state, dispatch) {
  const { $from, empty } = state.selection;
  if (!empty || $from.parent.type !== N.note) return false;
  if (dispatch) {
    const tr = state.tr.split($from.pos);
    dispatch(tr.scrollIntoView());
  }
  return true;
}

const notesOf = (unit) => {
  const notes = [];
  unit.forEach((child, _, i) => { if (i > 0) notes.push(child); });
  return notes;
};
const isEmptyUnit = (node) => node.type === N.unit && node.childCount === 1 && !node.firstChild.content.size;

// A number chip can only stand at the start of a unit's words (the stored unit has one number, before
// its text): moved anywhere else, it becomes words, so nothing is lost when the page is saved.
function chipsAsWords(fragment) {
  const pieces = [];
  fragment.forEach((child) => pieces.push(child.type === N.marker ? schema.text(`${child.attrs.value} `) : child));
  return Fragment.fromArray(pieces);
}

const hasChip = (fragment) => { let found = false; fragment.forEach((child) => { found ||= child.type === N.marker; }); return found; };

// The unit at `index` joins the one before it: its words after a space, its notes after that unit's
// notes. A number chip cannot stand inside words (it would be lost when saved), so it becomes words.
// An empty unit before it simply goes.
function joinUnits(state, index, dispatch) {
  const previous = state.doc.child(index - 1), unit = state.doc.child(index);
  const unitPos = unitStart(state.doc, index), previousPos = unitPos - previous.nodeSize;
  if (!dispatch) return true;
  if (isEmptyUnit(previous)) {
    const tr = state.tr.delete(previousPos, unitPos);
    dispatch(tr.setSelection(TextSelection.create(tr.doc, previousPos + 2)).scrollIntoView());
    return true;
  }
  const previousBody = previous.firstChild;
  const previousBodyEnd = previousPos + previousBody.nodeSize;
  const words = trimStart(chipsAsWords(unit.firstChild.content));
  const last = previousBody.lastChild;
  const needsSpace = previousBody.content.size > 0 && words.size > 0 && !(last && last.isText && /\s$/.test(last.text));
  const tr = state.tr.delete(unitPos, unitPos + unit.nodeSize);
  tr.insert(previousBodyEnd, needsSpace ? Fragment.from(schema.text(" ")).append(words) : words);
  const notes = notesOf(unit);
  if (notes.length) tr.insert(tr.mapping.map(unitPos) - 1, notes);
  tr.setSelection(TextSelection.create(tr.doc, previousBodyEnd + (needsSpace ? 1 : 0)));
  dispatch(tr.scrollIntoView());
  return true;
}

// Backspace at the start of a unit's words joins it to the unit before. An empty unit at the top of
// the page goes when another block follows; after a table, an empty unit goes and the cursor moves
// into the table; a unit with words stays.
function joinBackward(state, dispatch) {
  const { $from, empty } = state.selection;
  if (!empty || $from.parent.type !== N.body || $from.parentOffset !== 0) return false;
  const index = $from.index(0);
  if (index === 0) {
    if (state.doc.childCount > 1 && isEmptyUnit(state.doc.child(0))) {
      const next = state.doc.child(1);
      if (next.type === N.unit) return joinUnits(state, 1, dispatch);
      if (dispatch) {
        const tr = state.tr.delete(0, state.doc.child(0).nodeSize);
        dispatch(tr.setSelection(Selection.near(tr.doc.resolve(0), 1)).scrollIntoView());
      }
    }
    return true;
  }
  if (state.doc.child(index - 1).type === N.unit) return joinUnits(state, index, dispatch);
  if (isEmptyUnit(state.doc.child(index)) && dispatch) {
    const at = unitStart(state.doc, index);
    const tr = state.tr.delete(at, at + state.doc.child(index).nodeSize);
    dispatch(tr.setSelection(Selection.near(tr.doc.resolve(at), -1)).scrollIntoView());
  }
  return true;
}

// Delete at the end of a unit's words: the next unit's words join them, as Backspace does from the
// other side. The margin notes beside a unit never run into its words.
function joinForward(state, dispatch) {
  const { $from, empty } = state.selection;
  if (!empty || $from.parent.type !== N.body || $from.parentOffset !== $from.parent.content.size) return false;
  const index = $from.index(0);
  const next = state.doc.childCount > index + 1 ? state.doc.child(index + 1) : null;
  if (next && next.type === N.unit) {
    // The cursor stays where it was, before the words that joined (an empty unit simply goes).
    if (isEmptyUnit(state.doc.child(index))) return joinUnits(state, index + 1, dispatch);
    return joinUnits(state, index + 1, dispatch && ((tr) => dispatch(tr.setSelection(TextSelection.create(tr.doc, $from.pos)))));
  }
  if (next && isEmptyUnit(state.doc.child(index)) && dispatch) {
    const at = unitStart(state.doc, index);
    const tr = state.tr.delete(at, at + state.doc.child(index).nodeSize);
    dispatch(tr.setSelection(Selection.near(tr.doc.resolve(at), 1)).scrollIntoView());
  }
  return true;
}

// Backspace at the start of a margin note: an empty note goes; a note joins the note above it; the
// first note stays where it is (its words never run into the unit's words).
function noteBackward(state, dispatch) {
  const { $from, empty } = state.selection;
  if (!empty || $from.parent.type !== N.note || $from.parentOffset !== 0) return false;
  const note = $from.parent, start = $from.before();
  if (!dispatch) return true;
  if (!note.content.size) {
    const tr = state.tr.delete(start, start + note.nodeSize);
    dispatch(tr.setSelection(Selection.near(tr.doc.resolve(start), -1)).scrollIntoView());
  } else if ($from.index($from.depth - 1) > 1) {
    const previous = $from.node($from.depth - 1).child($from.index($from.depth - 1) - 1);
    const tr = state.tr.join(start);
    if (previous.content.size) tr.insertText(" ", start - 1);
    dispatch(tr.setSelection(TextSelection.create(tr.doc, start - 1 + (previous.content.size ? 1 : 0))).scrollIntoView());
  }
  return true;
}

// Delete at the end of a margin note: the next note joins it; the last note stays as it is.
function noteForward(state, dispatch) {
  const { $from, empty } = state.selection;
  if (!empty || $from.parent.type !== N.note || $from.parentOffset !== $from.parent.content.size) return false;
  const unit = $from.node($from.depth - 1), index = $from.index($from.depth - 1);
  if (index + 1 < unit.childCount && dispatch) {
    const tr = state.tr.join($from.after());
    if ($from.parent.content.size && unit.child(index + 1).content.size) tr.insertText(" ", $from.pos);
    dispatch(tr.setSelection(TextSelection.create(tr.doc, $from.pos)).scrollIntoView());
  }
  return true;
}

// Applies to every paragraph the selection touches (Ctrl/Cmd+A then a button changes the page).
function setUnitAttrs(change) {
  return (state, dispatch) => {
    const { from, to } = state.selection;
    const tr = state.tr;
    state.doc.nodesBetween(from, to, (node, pos) => {
      if (node.type === N.unit) {
        const attrs = change(node.attrs, node);
        if (attrs) tr.setNodeMarkup(pos, null, attrs);
      }
      return false;
    });
    if (!tr.docChanged) return false;
    if (dispatch) dispatch(tr);
    return true;
  };
}

// --- formatting --------------------------------------------------------------------------------------

// The runs of text in the selection a mark can go on: a unit's words, a caption or a table cell
// (every cell of a cell selection), never a number chip or a margin note.
function formattable(state, type) {
  const runs = [];
  for (const { $from, $to } of state.selection.ranges) {
    state.doc.nodesBetween($from.pos, $to.pos, (node, pos, parent) => {
      if (!node.isText || !parent.type.allowsMarkType(type)) return;
      const from = Math.max(pos, $from.pos), to = Math.min(pos + node.nodeSize, $to.pos);
      if (from < to) runs.push({ from, to, text: node.text.slice(from - pos, to - pos), marks: node.marks });
    });
  }
  return runs;
}

// Bold, italic and the rest, as in a word processor: over a selection the mark is added unless
// every word already has it (then it is removed); at the cursor it applies to the words typed next.
// Spaces at either end of the selection are left as they are.
export function toggleFormat(type) {
  return (state, dispatch) => {
    const { empty, $cursor } = state.selection;
    if (empty) {
      if (!$cursor || !$cursor.parent.type.allowsMarkType(type)) return false;
      if (dispatch) dispatch(type.isInSet(state.storedMarks || $cursor.marks()) ? state.tr.removeStoredMark(type) : state.tr.addStoredMark(type.create()));
      return true;
    }
    const runs = formattable(state, type);
    const words = runs.filter((run) => run.text.trim());
    if (!words.length) return false;
    if (dispatch) {
      const tr = state.tr;
      if (words.every((run) => type.isInSet(run.marks))) {
        runs.forEach((run) => tr.removeMark(run.from, run.to, type));
      } else {
        const first = words[0], last = words[words.length - 1];
        for (const run of runs.slice(runs.indexOf(first), runs.indexOf(last) + 1)) {
          const from = run === first ? run.from + run.text.length - run.text.trimStart().length : run.from;
          const to = run === last ? run.to - (run.text.length - run.text.trimEnd().length) : run.to;
          if (from < to) tr.addMark(from, to, type.create());
        }
      }
      dispatch(tr.scrollIntoView());
    }
    return true;
  };
}

// For the toolbar: whether each mark can be used here and whether it is on (at the cursor, or on
// every word of the selection).
function formatState(state) {
  const out = {};
  const { empty, $cursor } = state.selection;
  for (const [name, type] of Object.entries(schema.marks)) {
    if (empty) {
      const can = Boolean($cursor && $cursor.parent.type.allowsMarkType(type));
      out[name] = { can, on: can && Boolean(type.isInSet(state.storedMarks || $cursor.marks())) };
    } else {
      const words = formattable(state, type).filter((run) => run.text.trim());
      out[name] = { can: words.length > 0, on: words.length > 0 && words.every((run) => type.isInSet(run.marks)) };
    }
  }
  return out;
}

// --- pasting -----------------------------------------------------------------------------------------

const NO_SPACES = { start: false, end: false };
const ALNUM = /[\p{L}\p{N}]/u;

// The character beside a position, "" at the start or end of the words (a number chip starts them).
const charBefore = (node) => (node && node.isText ? node.text.at(-1) : "");
const charAfter = (node) => (!node ? "" : node.isText ? node.text[0] : "￼");

// Pasted words where they meet the words `before` and `after` them in a textblock (the nodes on
// either side; null at the start or end of the words), as a word processor leaves them. Words copied
// with a space (or a line break) at an end (`spaces`, or the words themselves) were copied as whole
// words: they keep that space and never run into a word at either end, so "a lumpsum " pasted
// against "pay" or against "tax." gives "pay a lumpsum tax.". Words copied without one join the
// words they touch, so a word cut short can be completed ("Inc" and "ome"). After the end of a
// sentence or clause (`clause`) they get a space. Never two spaces, none at the start or end of the
// words, and a space between words that share formatting (an underlined title) has it too.
function spacedWords(words, before, after, spaces, clause = false) {
  const first = words.firstChild, last = words.lastChild;
  const lead = spaces.start || Boolean(first && first.isText && /^\s/.test(first.text));
  const trail = spaces.end || Boolean(last && last.isText && /\s$/.test(last.text));
  let spaced = trimEnd(trimStart(words));
  if (!spaced.size) return spaced;
  const [b, a] = [charBefore(before), charAfter(after)];
  const touch = (x, y) => (lead || trail) && ALNUM.test(x) && ALNUM.test(y);
  const space = (node, edge) => schema.text(" ", node.marks.filter((mark) => mark.isInSet(edge.marks)));
  if (b && !/\s/.test(b) && (lead || clause || touch(b, charAfter(spaced.firstChild)))) spaced = Fragment.from(space(before, spaced.firstChild)).append(spaced);
  if (a && !/\s/.test(a) && (trail || touch(charBefore(spaced.lastChild), a))) spaced = spaced.append(Fragment.from(space(after, spaced.lastChild)));
  return spaced;
}

// Units pasted into a unit's words: the first one's words join the words before the cursor, the
// others follow as units of their own, and the words after the cursor end the last one. The margin
// notes stay beside the unit they were beside, as with Enter. Returns null where units cannot go.
// `spaces`: whether the copied text had a space at its start and at its end (spacedWords).
export function pasteUnits(state, blocks, open = { start: true, end: true }, spaces = NO_SPACES) {
  const tr = state.tr;
  if (!tr.selection.empty) tr.deleteSelection();
  const $at = tr.selection.$from;
  if ($at.parent.type !== N.body || $at.depth !== 2 || !blocks.length) return null;
  const since = tr.steps.length;
  const map = (pos, assoc = 1) => tr.mapping.slice(since).map(pos, assoc);
  const unit = $at.node(1), unitPos = $at.before(1), cursor = $at.pos;
  const list = blocks.slice();
  const first = open.start && list[0].type === N.unit ? list.shift() : null;
  const last = open.end && list.length && list[list.length - 1].type === N.unit ? list.pop() : null;
  const tail = $at.parent.content.cut($at.parentOffset);
  const after = [...list];
  let lastWords = null;
  if (last) {
    lastWords = spacedWords(last.firstChild.content, null, tail.firstChild, spaces);
    const moved = lastWords.size ? chipsAsWords(tail) : trimStart(tail);
    after.push(N.unit.create(last.attrs, [N.body.create(null, lastWords.append(moved)), ...notesOf(last)]));
  } else if (after.length && tail.size) {
    const kind = unit.attrs.kind === "heading" ? "paragraph" : unit.attrs.kind;
    after.push(N.unit.create({ kind, level: unit.attrs.level }, [N.body.create(null, trimStart(tail))]));
  }
  if (after.length) tr.delete(cursor, $at.end());
  let words = first ? first.firstChild.content : Fragment.empty;
  if ($at.parentOffset > 0 || hasChip($at.parent.content)) words = chipsAsWords(words);
  // Words pasted straight after the end of a sentence or clause get a space, as in a word processor.
  const before = $at.nodeBefore, start = words.firstChild;
  const clause = Boolean(before && before.isText && /[.;:!?,)\]]$/.test(before.text) && start && start.isText && /^[\p{L}\p{N}("“]/u.test(start.text));
  words = spacedWords(words, before, after.length ? null : $at.nodeAfter, spaces, clause);
  tr.insert(cursor, words);
  let caret = cursor + words.size;
  if (first && notesOf(first).length) tr.insert(map(unitPos + unit.nodeSize) - 1, notesOf(first));
  if (after.length) {
    const end = map(unitPos + unit.nodeSize);
    tr.insert(end, after);
    // The cursor goes where the pasted words end: in the last pasted unit, before the moved words.
    const pasted = last || !tail.size ? after.length - 1 : after.length - 2;
    let start = end;
    for (const node of after.slice(0, pasted)) start += node.nodeSize;
    const node = after[pasted];
    caret = last ? start + 2 + lastWords.size : node.type === N.unit ? start + node.firstChild.nodeSize : start + node.nodeSize - 1;
    const left = tr.doc.nodeAt(map(unitPos));
    if (isEmptyUnit(left)) {
      const steps = tr.steps.length;
      tr.delete(map(unitPos), map(unitPos) + left.nodeSize);
      caret = tr.mapping.slice(steps).map(caret);
    }
  }
  return tr.setSelection(Selection.near(tr.doc.resolve(caret), -1));
}

// Words pasted where units cannot go (a margin note, a caption, a cell): one line, a number chip as
// words, and the formatting kept where `parent` holds it (a margin note holds plain text).
export function pastedWords(blocks, parent) {
  const runs = [];
  const collect = (node) => {
    if (node.isText) runs.push({ text: node.text, marks: node.marks });
    else if (node.type === N.marker) runs.push({ text: `${node.attrs.value} `, marks: [] });
    else {
      if (node.isTextblock) runs.push({ text: " ", marks: [] });
      node.forEach(collect);
    }
  };
  blocks.forEach(collect);
  const nodes = [];
  for (const run of runs) {
    let value = run.text.replace(/\s+/g, " ");
    if (!nodes.length || nodes[nodes.length - 1].text.endsWith(" ")) value = value.replace(/^ /, "");
    if (value) nodes.push(schema.text(value, run.marks.filter((mark) => parent.allowsMarkType(mark.type))));
  }
  const last = nodes[nodes.length - 1];
  if (last && last.text.endsWith(" ")) {
    nodes.pop();
    if (last.text.length > 1) nodes.push(schema.text(last.text.slice(0, -1), last.marks));
  }
  return Fragment.from(nodes);
}

const isCell = (node) => node.type === N.table_cell || node.type === N.table_header;

// ProseMirror's clipboard parser puts each paragraph pasted from outside the page (a line of plain
// text, an HTML <p>) in the nearest textblock of where it goes, which in a cell is a cell of its
// own: the table plugin would then paste those cells over the cell under the cursor. At a cursor,
// or words, in one cell they are words, so they go in where the cursor is. Cells copied from the
// page come as rows, and a cell with a merge was not made by the parser: those go in as cells.
function wordsForCell(slice, state) {
  const { selection } = state, { $from, $to } = selection;
  if (!(selection instanceof TextSelection) || !$from.sameParent($to) || !isCell($from.parent)) return slice;
  const cells = [];
  slice.content.forEach((node) => cells.push(node));
  const parsed = cells.length && !slice.openStart && !slice.openEnd && cells.every((node) => isCell(node) && node.attrs.colspan === 1 && node.attrs.rowspan === 1);
  return parsed ? new Slice(pastedWords(cells, $from.parent.type), 0, 0) : slice;
}

// Pasting: within one unit's words, copied words go in as they are (formatting and chips kept);
// several units, or anything from outside the page, are cleaned into units (paste.js). A margin
// note, a caption or a cell takes the words on one line (pastedWords). Cells pasted into a table
// are placed by the table plugin before this runs (paragraphs pasted into a cell are not cells:
// wordsForCell). Wherever words go in, the spaces where they meet the words around them follow the
// copied text (spacedWords): the clipboard's plain text says whether it had a space (or a line
// break) at either end, which the cleaned units no longer show.
//
// A cell is read with its white space as it stands, so that its own line breaks survive (schema.js).
// The clipboard parser therefore also keeps, in cells of a table copied from another site or program,
// the line breaks and indentation of the HTML they arrive in, which nobody printed: those cells get
// their words on one line, as they always did (cellsOnOneLine). Cells copied from a page here are
// left as they are. ProseMirror hands the HTML over before it parses it, and only for a paste or
// drop that came as HTML.
let htmlFromOutside = false;

function cellsOnOneLine(slice) {
  const tidy = (fragment) => {
    const nodes = [];
    fragment.forEach((node) => {
      if (isCell(node)) nodes.push(node.copy(pastedWords([node], node.type)));
      else nodes.push(node.isText || node.isLeaf ? node : node.copy(tidy(node.content)));
    });
    return Fragment.from(nodes);
  };
  return new Slice(tidy(slice.content), slice.openStart, slice.openEnd);
}

const pastePlugin = new Plugin({
  props: {
    transformPastedHTML(html) {
      htmlFromOutside = !/data-pm-slice/.test(html);
      return html;
    },
    transformPasted(slice, view) {
      const outside = htmlFromOutside;
      htmlFromOutside = false;
      return wordsForCell(outside ? cellsOnOneLine(slice) : slice, view.state);
    },
    handlePaste(view, event, slice) {
      const data = event.clipboardData;
      const html = data ? data.getData("text/html") : "";
      const plain = data ? data.getData("text/plain") : "";
      const spaces = { start: /^\s/.test(plain), end: /\s$/.test(plain) };
      const { state } = view;
      const $from = state.selection.$from;
      let blocks, open = { start: true, end: true };
      if (/data-pm-slice/.test(html)) {
        blocks = [];
        slice.content.forEach((node) => blocks.push(node));
        if (!blocks.every((node) => node.type === N.unit || node.type === N.table_unit)) return pasteWords(view, (parent) => pastedWords(blocks, parent), spaces);
        const inline = blocks.length === 1 && blocks[0].type === N.unit && blocks[0].childCount === 1 && slice.openStart >= 2 && slice.openEnd >= 2;
        if (inline && $from.parent.type === N.body) {
          // A unit holds one number, at its start: a copied number goes in as one only there, in a unit
          // that has none; anywhere else it becomes words, as in a paste of several units (findings
          // 2026-11-16, item 26: the second number was dropped when the unit was saved).
          const body = blocks[0].firstChild;
          let chip = false, held = false;
          body.forEach((node) => { if (node.type === N.marker) chip = true; });
          $from.parent.forEach((node) => { if (node.type === N.marker) held = true; });
          const asWords = chip && (held || $from.parentOffset > 0);
          return pasteWords(view, (parent) => (asWords ? pastedWords([body], parent) : body.content), spaces);
        }
        open = { start: slice.openStart >= 2, end: slice.openEnd >= 2 };
      } else {
        const unit = $from.depth ? state.doc.child($from.index(0)) : null;
        const kind = unit && unit.type === N.unit ? unit.attrs.kind : "paragraph";
        const units = html ? unitsFromHTML(html) : unitsFromText(plain, kind);
        blocks = units.map((unit) => unitNode(unit));
      }
      if (!blocks.length) return true;
      const tr = $from.parent.type === N.body || !state.selection.empty ? pasteUnits(state, blocks, open, spaces) : null;
      if (!tr) return pasteWords(view, (parent) => pastedWords(blocks, parent), spaces);
      view.dispatch(tr.scrollIntoView().setMeta("uiEvent", "paste"));
      return true;
    },
  },
});

// Words put in over the selection: `words` gives them for the textblock they go into.
function pasteWords(view, words, spaces) {
  const tr = view.state.tr;
  if (!tr.selection.empty) tr.deleteSelection();
  const $at = tr.selection.$from;
  const spaced = $at.parent.inlineContent ? spacedWords(words($at.parent.type), $at.nodeBefore, $at.nodeAfter, spaces) : Fragment.empty;
  if (spaced.size) {
    tr.insert($at.pos, spaced).setSelection(TextSelection.create(tr.doc, $at.pos + spaced.size));
    view.dispatch(tr.scrollIntoView().setMeta("uiEvent", "paste"));
  }
  return true;
}

// --- commands ----------------------------------------------------------------------------------------

// The ranks a reviewer chooses from (the toolbar's Heading menu, and Ctrl/Cmd+Alt+1 pressed again on
// a heading); a reading may also give 5 or 6, which are kept and shown.
export const RANKS = [1, 2, 3, 4];

// Ctrl/Cmd+Alt+1 on headings: the next rank down (1, 2, 3, 4, then 1 again), the same for every
// heading selected, from the first one's (an unranked heading becomes 1). Anything else selected
// that is not a heading: it does not apply, and the key makes them headings.
function stepRank(state, dispatch) {
  const ranks = [];
  state.doc.nodesBetween(state.selection.from, state.selection.to, (node) => {
    if (node.type === N.unit) ranks.push(node.attrs.kind === "heading" ? rankOf("heading", node.attrs.rank) ?? 0 : -1);
    return false;
  });
  if (!ranks.length || ranks.includes(-1)) return false;
  const next = RANKS.find((rank) => rank > ranks[0]) ?? RANKS[0];
  return commands.rank(next)(state, dispatch);
}

export const commands = {
  mark: (type) => toggleFormat(schema.marks[type]),
  // Only a heading has a rank: one that becomes a paragraph or list item loses it.
  kind: (kind) => setUnitAttrs((attrs) => ({ ...attrs, kind, rank: rankOf(kind, attrs.rank) })),
  // A heading of rank 1 (the title) to 6, as printed: the units selected become headings of it.
  rank: (rank) => (isRank(rank) ? setUnitAttrs((attrs) => ({ ...attrs, kind: "heading", rank })) : () => false),
  stepRank,
  // Alignment as printed; choosing the kind's usual alignment clears the setting.
  align: (align) => setUnitAttrs((attrs) => ({ ...attrs, align: align === (attrs.kind === "heading" ? "center" : "left") ? null : align })),
  level: (delta) => setUnitAttrs((attrs, node) => {
    const current = attrs.level ?? derivedDepth(unitLead(node)) ?? 0;
    const level = Math.max(0, Math.min(3, current + delta));
    return { ...attrs, level };
  }),
  // Move the margin note under the cursor to the next (1) or previous (-1) paragraph.
  moveNote: (direction) => (state, dispatch) => {
    const { $from } = state.selection;
    if ($from.parent.type !== N.note) return false;
    const index = $from.index(0);
    let target = index + direction;
    while (target >= 0 && target < state.doc.childCount && state.doc.child(target).type !== N.unit) target += direction;
    if (target < 0 || target >= state.doc.childCount) return true;
    if (dispatch) {
      const note = $from.parent;
      const noteStart = $from.before($from.depth);
      const offset = $from.parentOffset;
      let tr = state.tr.delete(noteStart, noteStart + note.nodeSize);
      let pos = 0;
      for (let i = 0; i < target; i++) pos += tr.doc.child(i).nodeSize;
      const destination = pos + tr.doc.child(target).nodeSize - 1; // end of that unit: after its notes
      tr = tr.insert(destination, note);
      tr.setSelection(TextSelection.create(tr.doc, destination + 1 + Math.min(offset, note.content.size)));
      dispatch(tr.scrollIntoView());
    }
    return true;
  },
  splitItems: splitItems(false),
  splitAllItems: splitItems(true),
  removeUnit,
  addNote: (state, dispatch) => {
    const unit = unitAt(state.selection.$from);
    if (!unit || unit.node.type !== N.unit) return false;
    if (dispatch) {
      const at = unit.pos + unit.node.nodeSize - 1;
      const tr = state.tr.insert(at, N.note.create());
      tr.setSelection(TextSelection.create(tr.doc, at + 1));
      dispatch(tr.scrollIntoView());
    }
    return true;
  },
  insertTable: tables.insertTable,
  addParagraphBefore: tables.paragraphBesideTable(-1),
  addParagraphAfter: tables.paragraphBesideTable(1),
  addRowBefore: tables.addRowBefore,
  addRowAfter: tables.addRowAfter,
  addColumnBefore: tables.addColumnBefore,
  addColumnAfter: tables.addColumnAfter,
  deleteRow: tables.deleteRow,
  deleteColumn: tables.deleteColumn,
  mergeCells: tables.mergeCells,
  splitCell: tables.splitCell,
  toggleHeaderRow: tables.toggleHeaderRow,
  markIllegible: tables.markCells("illegible"),
  markUnsupported: tables.markCells("unsupported"),
  clearCellState: tables.markCells(null),
  deleteTable: tables.deleteTable,
  // The names the toolbar used before: a row below, a column to the right.
  addRow: tables.addRowAfter,
  addColumn: tables.addColumnAfter,
  findNext,
  replaceOne,
  replaceAll,
  undo,
  redo,
};

// Keys within the page; app.js lists them under "Keys".
export const keyCommands = {
  Enter: chainCommands(splitNote, splitUnit, tables.enterInTable, () => true),
  "Shift-Enter": () => true,
  Backspace: chainCommands(noteBackward, joinBackward),
  Delete: chainCommands(noteForward, joinForward),
  Tab: chainCommands(tables.nextCell(1), commands.level(1)),
  "Shift-Tab": chainCommands(tables.nextCell(-1), commands.level(-1)),
  "Mod-z": undo,
  "Mod-y": redo,
  "Shift-Mod-z": redo,
  "Mod-Alt-1": chainCommands(stepRank, commands.kind("heading")),
  "Mod-Alt-2": commands.kind("paragraph"),
  "Mod-Alt-3": commands.kind("list_item"),
  "Mod-Alt-n": commands.addNote,
  "Alt-Shift-ArrowDown": commands.moveNote(1),
  "Alt-Shift-ArrowUp": commands.moveNote(-1),
  "Mod-b": toggleFormat(schema.marks.strong),
  "Mod-i": toggleFormat(schema.marks.em),
  "Mod-u": toggleFormat(schema.marks.underline),
  "Mod-.": toggleFormat(schema.marks.sup),
  "Mod-,": toggleFormat(schema.marks.sub),
  "Mod-Alt-l": commands.align("left"),
  "Mod-Alt-e": commands.align("center"),
  "Mod-Alt-r": commands.align("right"),
  "Mod-Alt-j": commands.align("justify"),
  "Mod-g": findNext(1),
  "Shift-Mod-g": findNext(-1),
};

// The browser tells the editor of a new cursor a moment after the click. A command that follows at once
// (Return, or a toolbar button, from an agent's instant click) would still act on the old place, so the
// cursor is read at the click itself.
const caretAtClickPlugin = new Plugin({
  props: {
    handleDOMEvents: {
      click(view) {
        const drawn = view.dom.ownerDocument.getSelection();
        if (!(view.state.selection instanceof TextSelection) || !drawn.isCollapsed || !view.dom.contains(drawn.anchorNode)) return false;
        const $at = view.state.doc.resolve(view.posAtDOM(drawn.anchorNode, drawn.anchorOffset));
        if ($at.parent.inlineContent && $at.pos !== view.state.selection.head) {
          view.dispatch(view.state.tr.setSelection(TextSelection.create(view.state.doc, $at.pos)).setMeta("pointer", true));
        }
        return false;
      },
    },
  },
});

// Never let native contentEditable paragraph splits or newline inserts turn body text into a margin
// note (<aside class="note">, the only other child allowed by `unit: body note*`).
const safeEnterPlugin = new Plugin({
  props: {
    handleDOMEvents: {
      beforeinput(view, event) {
        if (event.inputType !== "insertParagraph" && event.inputType !== "insertLineBreak") return false;
        const parent = view.state.selection.$from.parent;
        if (parent.type === N.body) {
          event.preventDefault();
          splitUnit(view.state, view.dispatch);
          return true;
        }
        if (parent.type === N.note) {
          event.preventDefault();
          splitNote(view.state, view.dispatch);
          return true;
        }
        return false;
      },
    },
    handleTextInput(view, from, to, text) {
      if (text !== "\n" && text !== "\r\n" && text !== "\r") return false;
      const { $from } = view.state.selection;
      if ($from.parent.type === N.body) {
        const tr = view.state.tr.setSelection(TextSelection.create(view.state.doc, from, to));
        const next = view.state.apply(tr);
        if (splitUnit(next, (splitTr) => view.dispatch(splitTr))) return true;
      }
      if ($from.parent.type === N.note) {
        if (splitNote(view.state, view.dispatch)) return true;
      }
      return false;
    },
  },
});

const safeBaseKeymap = Object.fromEntries(
  Object.entries(baseKeymap).filter(([key]) => !/Enter$/i.test(key)),
);

// The plugins of a page, without the view (tests build states with them).
export function plugins(extra = []) {
  return [history(), caretAtClickPlugin, safeEnterPlugin, keymap(keyCommands), keymap(safeBaseKeymap), tableEditing(), tables.headerRows, pastePlugin, hangPlugin, findPlugin, ...extra];
}

// --- the editor ------------------------------------------------------------------------------------

export function createEditor(mount, { units, machineUnits, flags, visibleFlag, pausedState, onChange, onFlagClick, onUnitFocus, onSelect, onMarkerEdit, onFind, onEscape, onNotice, label = "Page text", editable = true }) {
  // Keys that reach beyond the page: Ctrl/Cmd+F opens the find bar, Escape (and Alt+F10, as in a
  // word processor) moves to the toolbar, so the keyboard is never trapped in the text.
  const outside = keymap({
    "Mod-f": () => Boolean(onFind && (onFind(), true)),
    Escape: () => Boolean(onEscape && (onEscape(), true)),
    "Alt-F10": () => Boolean(onEscape && (onEscape(), true)),
  });
  let lastUnit = -1;
  const notes = [];
  const state = pausedState || EditorState.create({ doc: toDoc(units, notes), plugins: plugins([outside, flagPlugin(flags, machineUnits, units, onFlagClick, visibleFlag)]) });
  const view = new EditorView(mount, {
    state,
    editable: () => editable,
    attributes: { role: "textbox", "aria-multiline": "true", "aria-label": label },
    dispatchTransaction(tr) {
      const previous = view.state;
      const next = previous.apply(tr);
      view.updateState(next);
      if (tr.docChanged && onChange) {
        // If typing removed a highlight, offer its flag in the bar instead.
        const count = state => flagKey.getState(state).find().length;
        onChange(readingChanges(tr), count(previous) !== count(next));
      }
      const index = next.selection.$from.depth ? next.selection.$from.index(0) : -1;
      if (index !== lastUnit) { lastUnit = index; onUnitFocus && onUnitFocus(index); }
      // Formatting turned on at the cursor changes only the stored marks: the toolbar shows it too.
      if (tr.selectionSet || tr.docChanged || tr.storedMarksSet) onSelect && onSelect(index);
    },
    handleDoubleClickOn(view2, pos, node, nodePos) {
      if (editable && node.type === N.marker && onMarkerEdit) {
        const dom = view2.nodeDOM(nodePos);
        const rect = dom && dom.getBoundingClientRect ? dom.getBoundingClientRect() : null;
        onMarkerEdit(node.attrs.value, (value) => {
          const current = view2.state.doc.nodeAt(nodePos);
          if (!current || current.type !== N.marker) return;
          const tr = value ? view2.state.tr.setNodeMarkup(nodePos, null, { value, source: null }) : view2.state.tr.delete(nodePos, nodePos + 1);
          view2.dispatch(tr);
          view2.focus();
        }, rect);
        return true;
      }
      return false;
    },
  });
  if (notes.length && onNotice) onNotice(notes.join("; "));

  return {
    view,
    units: () => fromDoc(view.state.doc),
    run(command, { focus = true } = {}) { const done = command(view.state, view.dispatch); if (focus) view.focus(); return done; },
    // Replace the flagged words with a check reading's words (or remove / insert them).
    applyReading(id, words, reader) {
      const tr = readingTransaction(view.state, id, words, reader);
      if (!tr) return false;
      view.dispatch(tr);
      return true;
    },
    resolve(ids, resolution) { view.dispatch(resolutionTransaction(view.state, ids, resolution)); },
    reveal(id) {
      const range = flagRange(view.state, id);
      if (!range) return false;
      view.dispatch(view.state.tr.setSelection(TextSelection.create(view.state.doc, range.from)).scrollIntoView());
      view.focus();
      return true;
    },
    highlighted: (id) => Boolean(flagRange(view.state, id)),
    inNote: () => view.state.selection.$from.parent.type === N.note,
    // What the toolbar shows: which buttons apply where the cursor is, and which are on.
    status() {
      const st = view.state;
      const { $from } = st.selection;
      const kinds = new Set(), aligns = new Set(), ranks = new Set();
      st.doc.nodesBetween(st.selection.from, st.selection.to, (node) => {
        if (node.type === N.unit) {
          kinds.add(node.attrs.kind);
          aligns.add(node.attrs.align || (node.attrs.kind === "heading" ? "center" : "left"));
          ranks.add(rankOf(node.attrs.kind, node.attrs.rank));
        }
        return false;
      });
      const can = (command) => Boolean(editable && command(st));
      return {
        formats: formatState(st),
        kind: kinds.size === 1 ? [...kinds][0] : null,
        // The rank of the headings selected when they all have the same one; null otherwise.
        rank: ranks.size === 1 ? [...ranks][0] : null,
        align: aligns.size === 1 ? [...aligns][0] : null,
        inNote: $from.parent.type === N.note,
        inTable: isInTable(st) || st.selection instanceof CellSelection,
        headerRow: tables.inHeaderRow(st),
        cellState: tables.cellStateAt(st),
        can: Object.fromEntries(["addParagraphBefore", "addParagraphAfter", "addRowBefore", "addRowAfter", "addColumnBefore", "addColumnAfter", "deleteRow", "deleteColumn", "mergeCells", "splitCell", "toggleHeaderRow", "markIllegible", "markUnsupported", "clearCellState", "deleteTable", "addNote", "splitItems", "insertTable"]
          .map((name) => [name, can(commands[name])])),
        find: findStatus(st),
      };
    },
    hints: () => pageHints(view.state.doc),
    // Find on the page: the query and options, then how many matches and which is selected.
    find(query, options = {}) {
      view.dispatch(view.state.tr.setMeta(findKey, { query, options }));
      return findStatus(view.state);
    },
    findStatus: () => findStatus(view.state),
    // The words around the cursor, to find the printed line it sits on.
    caretContext() {
      const { $from } = view.state.selection;
      const text = $from.parent.textContent;
      const at = Math.min($from.parentOffset, text.length);
      return { index: $from.depth ? $from.index(0) : -1, before: text.slice(Math.max(0, at - 80), at), after: text.slice(at, at + 80) };
    },
    // Open flags in document order, with the DOM element that shows each one.
    openFlags() {
      return flagKey.getState(view.state).find().sort((a, b) => a.from - b.from).map((d) => ({ id: d.spec.flag, from: d.from }));
    },
    flagElement(id) {
      return view.dom.querySelector(`[data-flag="${CSS.escape(id)}"]`);
    },
    // Whether a check reading can be applied to this flag with one click.
    applicable(id, words, reader) {
      return applicable(view.state, flagRange(view.state, id), words, reader);
    },
    focusUnit(index) {
      if (index < 0 || index >= view.state.doc.childCount) return;
      let pos = 0;
      for (let i = 0; i < index; i++) pos += view.state.doc.child(i).nodeSize;
      view.dispatch(view.state.tr.setSelection(TextSelection.near(view.state.doc.resolve(pos + 2))).scrollIntoView());
      view.focus();
    },
    destroy: () => view.destroy(),
  };
}
