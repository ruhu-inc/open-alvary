// The editor's commands and the units <-> document round trip, on editor states without a view.
// Run with `npm test` (node --test).

import { test } from "node:test";
import assert from "node:assert/strict";
import { Fragment, Slice } from "prosemirror-model";
import { EditorState, TextSelection, NodeSelection } from "prosemirror-state";
import { baseKeymap } from "prosemirror-commands";
import { CellSelection, TableMap, handlePaste as tablePaste } from "prosemirror-tables";
import { schema, toDoc, fromDoc, commands, pageHints, keyCommands, plugins, pasteUnits, pastedWords, unitNode, unitsFromText, tableLayout, initialDecorations, flagPlugin, readingTransaction, resolutionTransaction, readingChanges } from "../src/editor.js";
import { formatted } from "../src/schema.js";
import { cellStateAt } from "../src/tables.js";
import { findKey } from "../src/find.js";
import { joinedItems, describesPicture } from "../src/hints.js";
import { readFileSync } from "node:fs";

const N = schema.nodes;

// --- helpers ---------------------------------------------------------------------------------------

function stateOf(units) {
  return EditorState.create({ doc: toDoc(units), plugins: plugins() });
}

function apply(state, command) {
  let next = state;
  const done = command(state, (tr) => { next = state.apply(tr); });
  return { state: next, done };
}

// A key as the editor handles it: the page's own keys, then the standard ones.
function press(state, key) {
  for (const command of [keyCommands[key], baseKeymap[key]]) {
    if (!command) continue;
    const result = apply(state, command);
    if (result.done) return result.state;
  }
  return state;
}

// Position of a unit's words (after its chip, if any) plus `offset`.
function inWords(doc, index, offset = 0) {
  let pos = 0;
  for (let i = 0; i < index; i++) pos += doc.child(i).nodeSize;
  const body = doc.child(index).firstChild;
  const chip = body.firstChild && body.firstChild.type === N.marker ? 1 : 0;
  return pos + 2 + chip + offset;
}

function select(state, from, to = from) {
  return state.apply(state.tr.setSelection(TextSelection.create(state.doc, from, to)));
}

// The slice ProseMirror's clipboard parser makes of paragraphs from outside the page (lines of
// plain text, HTML <p> blocks) pasted into a cell: each one in the nearest textblock of the
// context, which there is a cell. Each paragraph is a string or text nodes.
function parsedInCell(...paragraphs) {
  const cells = paragraphs.map((p) => N.table_cell.create(null, typeof p === "string" ? schema.text(p) : p));
  return new Slice(Fragment.from(cells), 0, 0);
}

// The slice every plugin's transformPasted makes of what the clipboard parser made.
function transformed(state, slice) {
  const view = { state };
  return state.plugins.reduce((s, plugin) => (plugin.props.transformPasted ? plugin.props.transformPasted.call(plugin, s, view, false) : s), slice);
}

// A paste as the view runs it once the clipboard is parsed: the slice transformed, then the first
// plugin whose handlePaste takes it (the table plugin's comes before the page's own).
function paste(state, slice, clipboard = {}) {
  const view = { state, dispatch(tr) { view.state = view.state.apply(tr); } };
  const event = { clipboardData: { getData: (type) => clipboard[type] || "" } };
  const pasted = transformed(state, slice);
  if (!state.plugins.some((plugin) => plugin.props.handlePaste && plugin.props.handlePaste.call(plugin, view, event, pasted))) {
    view.dispatch(view.state.tr.replaceSelection(pasted));
  }
  return view.state;
}

// Start of the text of the n-th textblock of a kind (a note, a cell, a caption), in document order.
function inBlock(doc, type, n = 0, offset = 0) {
  let found = null, seen = 0;
  doc.descendants((node, pos) => {
    if (found !== null) return false;
    if (node.type === type && seen++ === n) found = pos + 1 + offset;
    return found === null;
  });
  return found;
}

const TAX_TABLE = {
  kind: "table",
  caption: "",
  header_rows: 2,
  rows: [["Annual Taxable Income (RWF)", "", "Tax Rate"], ["From", "To", ""], ["0", "360,000", "0%"], ["360,001", "1,200,000", "20%"]],
  spans: [[0, 0, 1, 2], [0, 2, 2, 1]],
};

const PAGE = [
  { kind: "heading", text: "Article 3: Purpose of this Law", marks: [{ type: "italic", start: 0, end: 10 }] },
  { kind: "paragraph", text: "The Commission shall have powers to —", marker: "6.", marker_source: ["azure", "mineru"], notes: ["Powers of the Commission"] },
  { kind: "list_item", text: "oversee the implementation of this Act;", marker: "(a)", level: 2, align: "justify", marks: [{ type: "bold", start: 0, end: 7 }, { type: "superscript", start: 12, end: 26 }] },
  TAX_TABLE,
  { kind: "paragraph", text: "Small enterprises must pay a lumpsum tax." },
];

// --- units <-> document -----------------------------------------------------------------------------

test("stored units come back from the document unchanged", () => {
  assert.deepEqual(fromDoc(toDoc(PAGE)), PAGE);
});

// --- heading ranks ----------------------------------------------------------------------------------

const RANKED = [
  { kind: "heading", rank: 1, text: "LAW N° 020/2023 OF 31/03/2023 ON TAX PROCEDURES" },
  { kind: "heading", rank: 2, text: "CHAPTER ONE: GENERAL PROVISIONS", align: "left" },
  { kind: "heading", rank: 6, text: "Definitions", marks: [{ type: "italic", start: 0, end: 11 }] },
  { kind: "heading", text: "Purpose of this Law" },
  { kind: "paragraph", text: "This Law determines tax procedures." },
];

// The unit's DOM as the editor draws it, read back as copy and paste reads it.
function throughDOM(node) {
  const [, attrs] = N.unit.spec.toDOM(node);
  const dataset = Object.fromEntries(Object.entries(attrs).filter(([key]) => key.startsWith("data-")).map(([key, value]) => [key.slice(5), value]));
  return { attrs, parsed: N.unit.spec.parseDOM[0].getAttrs({ dataset }) };
}

test("a heading's rank comes back from the document and from its markup; unranked headings stay unranked", () => {
  assert.deepEqual(fromDoc(toDoc(RANKED)), RANKED);
  assert.equal("rank" in fromDoc(toDoc([PAGE[0]]))[0], false);
  const doc = toDoc(RANKED);
  const { attrs, parsed } = throughDOM(doc.child(1));
  assert.equal(attrs.class, "u heading h2 align-left");
  assert.equal(attrs["data-rank"], "2");
  assert.equal(parsed.rank, 2);
  assert.equal(throughDOM(doc.child(3)).attrs["data-rank"], undefined);
  assert.equal(throughDOM(doc.child(3)).parsed.rank, null);
});

test("a rank on anything but a heading, or out of range, is not kept", () => {
  const units = fromDoc(toDoc([{ kind: "paragraph", text: "Words", rank: 2 }, { kind: "heading", text: "Title", rank: 7 }, { kind: "heading", text: "Title", rank: true }]));
  assert.deepEqual(units, [{ kind: "paragraph", text: "Words" }, { kind: "heading", text: "Title" }, { kind: "heading", text: "Title" }]);
  assert.equal(N.unit.spec.parseDOM[0].getAttrs({ dataset: { kind: "paragraph", rank: "2" } }).rank, null);
});

test("Heading 2 makes the units selected headings of rank 2; a heading made a paragraph loses its rank", () => {
  let state = stateOf(RANKED.slice(3));
  state = select(state, inWords(state.doc, 0, 2), inWords(state.doc, 1, 2));
  state = apply(state, commands.rank(2)).state;
  assert.deepEqual(fromDoc(state.doc).map((u) => [u.kind, u.rank]), [["heading", 2], ["heading", 2]]);
  state = apply(state, commands.kind("paragraph")).state;
  assert.deepEqual(fromDoc(state.doc), [{ kind: "paragraph", text: "Purpose of this Law" }, { kind: "paragraph", text: "This Law determines tax procedures." }]);
  assert.equal(apply(state, commands.rank(0)).done, false);
  assert.equal(apply(state, commands.rank(7)).done, false);
});

test("Ctrl/Cmd+Alt+1 makes a heading; pressed again it steps the rank down, 4 back to 1", () => {
  let state = stateOf([{ kind: "paragraph", text: "Purpose of this Law" }]);
  state = select(state, inWords(state.doc, 0, 3));
  const ranks = [];
  for (let i = 0; i < 6; i++) {
    state = press(state, "Mod-Alt-1");
    const [unit] = fromDoc(state.doc);
    assert.equal(unit.kind, "heading");
    ranks.push(unit.rank ?? null);
  }
  assert.deepEqual(ranks, [null, 1, 2, 3, 4, 1]);
  state = press(state, "Mod-Alt-2");
  assert.deepEqual(fromDoc(state.doc), [{ kind: "paragraph", text: "Purpose of this Law" }]);
});

test("Ctrl/Cmd+Alt+1 over headings and a paragraph makes them all headings and leaves the ranks", () => {
  let state = stateOf([RANKED[1], RANKED[4]]);
  state = select(state, inWords(state.doc, 0, 2), inWords(state.doc, 1, 2));
  state = press(state, "Mod-Alt-1");
  assert.deepEqual(fromDoc(state.doc).map((u) => [u.kind, u.rank]), [["heading", 2], ["heading", undefined]]);
  state = press(state, "Mod-Alt-1"); // all headings now: every one takes the rank after the first one's
  assert.deepEqual(fromDoc(state.doc).map((u) => u.rank), [3, 3]);
});

test("Enter in a ranked heading: the words after it are a paragraph; at its start, a heading of the same rank opens above", () => {
  let state = stateOf([RANKED[1]]);
  state = select(state, inWords(state.doc, 0, 12));
  state = press(state, "Enter");
  assert.deepEqual(fromDoc(state.doc), [{ ...RANKED[1], text: "CHAPTER ONE:" }, { kind: "paragraph", text: "GENERAL PROVISIONS" }]);
  state = select(state, inWords(state.doc, 0));
  state = press(state, "Enter");
  assert.deepEqual(fromDoc(state.doc)[0], { kind: "heading", rank: 2, text: "" });
});

test("a merged table keeps its grid, merges and header rows", () => {
  const doc = toDoc([TAX_TABLE]);
  const table = doc.child(0).child(1);
  assert.equal(table.child(0).childCount, 2); // the covered position is not a cell
  assert.equal(table.child(0).child(0).type, N.table_header);
  assert.deepEqual({ ...table.child(0).child(0).attrs }, { colspan: 2, rowspan: 1, colwidth: null, state: null });
  assert.equal(table.child(2).child(0).type, N.table_cell);
  assert.deepEqual(fromDoc(doc), [TAX_TABLE]);
});

test("a short row is filled out to the table's width", () => {
  const units = fromDoc(toDoc([{ kind: "table", caption: "", header_rows: 0, rows: [["a", "b"], ["c"]] }]));
  assert.deepEqual(units[0].rows, [["a", "b"], ["c", ""]]);
});

// Footnote markers, units and emphasis in a table, as legal tables print them.
const AREA_TABLE = {
  kind: "table",
  caption: "Table 1: Plot sizes",
  caption_marks: [{ type: "italic", start: 0, end: 7 }],
  header_rows: 1,
  rows: [["Zone", "Area (m2)", "Note"], ["R1", "450", "minimum1"], ["Total", "", ""]],
  spans: [[2, 0, 1, 3]],
  cell_marks: {
    "0,0": [{ type: "bold", start: 0, end: 4 }],
    "0,1": [{ type: "bold", start: 0, end: 4 }, { type: "superscript", start: 7, end: 8 }],
    "1,2": [{ type: "underline", start: 0, end: 7 }, { type: "superscript", start: 7, end: 8 }],
    "2,0": [{ type: "bold", start: 0, end: 5 }],
  },
};

test("a table's formatting, in its cells and caption, comes back from the document unchanged", () => {
  assert.deepEqual(fromDoc(toDoc([AREA_TABLE])), [AREA_TABLE]);
  const cell = toDoc([AREA_TABLE]).child(0).child(1).child(0).child(1); // a header cell
  assert.deepEqual(cell.content.content.map((n) => [n.text, n.marks.map((m) => m.type.name)]), [["Area", ["strong"]], [" (m", []], ["2", ["sup"]], [")", []]]);
});

test("a table without formatting comes back byte for byte; a covered position never holds marks", () => {
  assert.equal(JSON.stringify(fromDoc(toDoc([TAX_TABLE]))[0]), JSON.stringify(TAX_TABLE));
  const covered = { kind: "table", caption: "", header_rows: 0, rows: [["abc", ""]], spans: [[0, 0, 1, 2]], cell_marks: { "0,1": [{ type: "bold", start: 0, end: 3 }] } };
  const { cell_marks: _, ...unmarked } = covered;
  assert.deepEqual(fromDoc(toDoc([covered])), [unmarked]);
});

test("a merge that would hide words is shown apart, and said so", () => {
  const notes = [];
  const unit = { kind: "table", caption: "", header_rows: 0, rows: [["a", "hidden"], ["c", "d"]], spans: [[0, 0, 1, 2]] };
  const doc = toDoc([unit], notes);
  assert.equal(notes.length, 1);
  assert.deepEqual(fromDoc(doc)[0].rows, unit.rows);
  assert.equal(fromDoc(doc)[0].spans, undefined);
});

test("the reading view lays a table out as the editor does: each merge once, its covered positions left out", () => {
  const layout = tableLayout(TAX_TABLE);
  assert.equal(layout.header, 2);
  assert.deepEqual([...layout.extent], [["0,0", [1, 2]], ["0,2", [2, 1]]]);
  assert.deepEqual([...layout.covered], ["0,1", "1,2"]);
  assert.equal(layout.undone, 0);
  const hiding = tableLayout({ kind: "table", rows: [["a", "hidden"], ["c"]], spans: [[0, 0, 1, 2]] });
  assert.deepEqual(hiding.rows, [["a", "hidden"], ["c", ""]]);
  assert.equal(hiding.covered.size, 0);
  assert.equal(hiding.undone, 1);
});

// --- formatting ---------------------------------------------------------------------------------------

test("bold over words of which some are bold makes them all bold", () => {
  let state = stateOf([{ kind: "paragraph", text: "Small enterprises must pay", marks: [{ type: "bold", start: 6, end: 17 }] }]);
  state = select(state, inWords(state.doc, 0), inWords(state.doc, 0, 26));
  state = apply(state, commands.mark("strong")).state;
  assert.deepEqual(fromDoc(state.doc)[0].marks, [{ type: "bold", start: 0, end: 26 }]);
  state = apply(state, commands.mark("strong")).state; // every word bold: now removed
  assert.equal(fromDoc(state.doc)[0].marks, undefined);
});

test("bold never goes on a number chip, and spaces at the ends stay plain", () => {
  let state = stateOf([PAGE[1]]);
  const start = inWords(state.doc, 0) - 1; // before the chip
  state = select(state, start, inWords(state.doc, 0, 4));
  state = apply(state, commands.mark("strong")).state;
  assert.equal(state.doc.child(0).firstChild.firstChild.marks.length, 0);
  assert.deepEqual(fromDoc(state.doc)[0].marks, [{ type: "bold", start: 0, end: 3 }]);
});

test("formatting does not apply in a margin note", () => {
  let state = stateOf(PAGE);
  state = select(state, inBlock(state.doc, N.note, 0, 1), inBlock(state.doc, N.note, 0, 5));
  assert.equal(apply(state, commands.mark("strong")).done, false);
});

test("bold in a cell, a header cell and a caption; superscript typed at the cursor in a cell", () => {
  let state = stateOf([{ kind: "table", caption: "Rates of tax", header_rows: 1, rows: [["Band", "Rate"], ["Area in m", "20%"]] }]);
  state = select(state, inBlock(state.doc, N.table_cell, 0, 8), inBlock(state.doc, N.table_cell, 0, 9)); // "m"
  state = apply(state, commands.mark("strong")).state;
  state = select(state, inBlock(state.doc, N.table_header, 1), inBlock(state.doc, N.table_header, 1, 4)); // "Rate"
  state = apply(state, commands.mark("em")).state;
  state = select(state, inBlock(state.doc, N.table_caption, 0, 0), inBlock(state.doc, N.table_caption, 0, 5));
  state = apply(state, commands.mark("strong")).state;
  state = select(state, inBlock(state.doc, N.table_cell, 0, 9)); // after "m"
  state = press(state, "Mod-b"); // bold off for what is typed next
  state = press(state, "Mod-.");
  state = state.apply(state.tr.insertText("2"));
  const unit = fromDoc(state.doc)[0];
  assert.deepEqual(unit.rows, [["Band", "Rate"], ["Area in m2", "20%"]]);
  assert.deepEqual(unit.caption_marks, [{ type: "bold", start: 0, end: 5 }]);
  assert.deepEqual(unit.cell_marks, {
    "0,1": [{ type: "italic", start: 0, end: 4 }],
    "1,0": [{ type: "bold", start: 8, end: 9 }, { type: "superscript", start: 9, end: 10 }],
  });
});

test("bold over selected cells formats every cell; again, it comes off", () => {
  let state = stateOf([{ kind: "table", caption: "", header_rows: 0, rows: [["From", "To"], ["0", "360,000"]] }]);
  const a = inBlock(state.doc, N.table_cell, 0) - 1, d = inBlock(state.doc, N.table_cell, 3) - 1;
  state = state.apply(state.tr.setSelection(CellSelection.create(state.doc, a, d)));
  assert.equal(apply(state, commands.mark("strong")).done, true);
  state = apply(state, commands.mark("strong")).state;
  assert.deepEqual(fromDoc(state.doc)[0].cell_marks, {
    "0,0": [{ type: "bold", start: 0, end: 4 }], "0,1": [{ type: "bold", start: 0, end: 2 }],
    "1,0": [{ type: "bold", start: 0, end: 1 }], "1,1": [{ type: "bold", start: 0, end: 7 }],
  });
  state = apply(state, commands.mark("strong")).state;
  assert.equal(fromDoc(state.doc)[0].cell_marks, undefined);
});

test("bold at the cursor applies to the words typed next", () => {
  let state = stateOf([{ kind: "paragraph", text: "Words" }]);
  state = select(state, inWords(state.doc, 0, 5));
  state = apply(state, commands.mark("strong")).state;
  state = state.apply(state.tr.insertText(" more"));
  assert.deepEqual(fromDoc(state.doc)[0], { kind: "paragraph", text: "Words more", marks: [{ type: "bold", start: 5, end: 10 }] });
});

test("bold across units and a table formats every word, in the cells too", () => {
  let state = stateOf(PAGE);
  state = state.apply(state.tr.setSelection(TextSelection.create(state.doc, inWords(state.doc, 2), inWords(state.doc, 4, 5))));
  state = apply(state, commands.mark("strong")).state;
  const units = fromDoc(state.doc);
  assert.deepEqual(units[2].marks.find((m) => m.type === "bold"), { type: "bold", start: 0, end: 39 });
  const bold = {};
  TAX_TABLE.rows.forEach((row, r) => row.forEach((cell, c) => { if (cell) bold[`${r},${c}`] = [{ type: "bold", start: 0, end: cell.length }]; }));
  assert.deepEqual(units[3], { ...TAX_TABLE, cell_marks: bold });
  assert.deepEqual(units[4].marks, [{ type: "bold", start: 0, end: 5 }]);
});

// --- Enter, Backspace, Delete -------------------------------------------------------------------------

test("Backspace at the start of a margin note never runs it into the words", () => {
  let state = stateOf([PAGE[1]]);
  state = select(state, inBlock(state.doc, N.note));
  state = press(state, "Backspace");
  assert.deepEqual(fromDoc(state.doc), [PAGE[1]]);
});

test("Backspace removes an empty note and joins a note to the note above", () => {
  let state = stateOf([{ kind: "paragraph", text: "Words", notes: ["First", "Second"] }]);
  state = select(state, inBlock(state.doc, N.note, 1));
  state = press(state, "Backspace");
  assert.deepEqual(fromDoc(state.doc)[0].notes, ["First Second"]);
  state = apply(state, commands.addNote).state;
  state = press(state, "Backspace");
  assert.deepEqual(fromDoc(state.doc)[0].notes, ["First Second"]);
});

test("Delete at the end of a unit's words joins the next unit with a space, its number kept as words", () => {
  let state = stateOf([{ kind: "paragraph", text: "The end.", notes: ["Beside"] }, PAGE[2]]);
  state = select(state, inWords(state.doc, 0, 8));
  state = press(state, "Delete");
  const [unit] = fromDoc(state.doc);
  assert.equal(unit.text, "The end. (a) oversee the implementation of this Act;");
  assert.deepEqual(unit.notes, ["Beside"]);
  assert.deepEqual(unit.marks, [{ type: "bold", start: 13, end: 20 }, { type: "superscript", start: 25, end: 39 }]);
  assert.equal(state.selection.from, inWords(state.doc, 0, 8));
});

test("Backspace at the start of a unit after an empty one removes the empty one", () => {
  let state = stateOf([{ kind: "paragraph", text: "" }, PAGE[0]]);
  state = select(state, inWords(state.doc, 1));
  state = press(state, "Backspace");
  assert.deepEqual(fromDoc(state.doc), [PAGE[0]]);
});

test("Backspace inside an empty top unit removes it when another block follows", () => {
  let state = stateOf([{ kind: "paragraph", text: "" }, PAGE[0]]);
  state = select(state, inWords(state.doc, 0));
  state = press(state, "Backspace");
  assert.deepEqual(fromDoc(state.doc), [PAGE[0]]);

  let beforeTable = stateOf([{ kind: "paragraph", text: "" }, TAX_TABLE]);
  beforeTable = select(beforeTable, inWords(beforeTable.doc, 0));
  beforeTable = press(beforeTable, "Backspace");
  assert.deepEqual(fromDoc(beforeTable.doc), [TAX_TABLE]);

  let sole = stateOf([{ kind: "paragraph", text: "" }]);
  sole = select(sole, inWords(sole.doc, 0));
  sole = press(sole, "Backspace");
  assert.deepEqual(fromDoc(sole.doc), [{ kind: "paragraph", text: "" }]);
});

test("Enter at the start of the words opens a unit above; the notes stay", () => {
  let state = stateOf([{ kind: "paragraph", text: "Words", notes: ["Note"] }]);
  state = select(state, inWords(state.doc, 0));
  state = press(state, "Enter");
  assert.deepEqual(fromDoc(state.doc), [{ kind: "paragraph", text: "" }, { kind: "paragraph", text: "Words", notes: ["Note"] }]);
});

test("Enter mid-paragraph or over selected words splits into a new unit, never a margin note", () => {
  let state = stateOf([{ kind: "paragraph", text: "First sentence. Second sentence.", notes: ["Side note"] }]);
  state = select(state, inWords(state.doc, 0, 15));
  state = press(state, "Enter");
  assert.deepEqual(fromDoc(state.doc), [
    { kind: "paragraph", text: "First sentence.", notes: ["Side note"] },
    { kind: "paragraph", text: "Second sentence." },
  ]);

  let selected = stateOf([{ kind: "list_item", text: "a. First item b. Second item", notes: ["Note"] }]);
  selected = select(selected, inWords(selected.doc, 0, 13), inWords(selected.doc, 0, 14)); // select the space
  selected = press(selected, "Enter");
  assert.deepEqual(fromDoc(selected.doc), [
    { kind: "list_item", text: "a. First item", notes: ["Note"] },
    { kind: "list_item", text: "b. Second item" },
  ]);
});

// --- tables -------------------------------------------------------------------------------------------

test("Backspace and Delete at a cell's edges leave the table whole", () => {
  let state = stateOf([TAX_TABLE]);
  state = select(state, inBlock(state.doc, N.table_cell, 1));
  state = press(state, "Backspace");
  state = select(state, inBlock(state.doc, N.table_cell, 0, 4));
  state = press(state, "Delete");
  assert.deepEqual(fromDoc(state.doc), [TAX_TABLE]);
});

test("rows added below the header rows are body rows; inside them, header rows", () => {
  let state = stateOf([TAX_TABLE]);
  state = select(state, inBlock(state.doc, N.table_header, 2, 1)); // "From", the last header row
  state = apply(state, commands.addRowAfter).state;
  let table = fromDoc(state.doc)[0];
  assert.equal(table.header_rows, 2);
  assert.deepEqual(table.rows[2], ["", "", ""]);
  state = apply(state, commands.addRowBefore).state;
  table = fromDoc(state.doc)[0];
  assert.equal(table.header_rows, 3);
  assert.deepEqual(table.spans, [[0, 0, 1, 2], [0, 2, 3, 1]]);
  assert.equal(state.doc.child(0).child(1).child(1).child(0).type, N.table_header);
});

test("deleting a header row lowers the header count; deleting every row deletes the table", () => {
  let state = stateOf([TAX_TABLE, PAGE[4]]);
  state = select(state, inBlock(state.doc, N.table_header, 2, 1));
  state = apply(state, commands.deleteRow).state;
  assert.equal(fromDoc(state.doc)[0].header_rows, 1);
  const cells = state.doc.child(0).child(1);
  const start = 1 + state.doc.child(0).child(0).nodeSize + 1;
  const first = start + 1, last = start + cells.content.size - cells.lastChild.nodeSize + 1 + cells.lastChild.content.size - cells.lastChild.lastChild.nodeSize;
  state = state.apply(state.tr.setSelection(CellSelection.create(state.doc, first, last)));
  state = apply(state, commands.deleteRow).state;
  assert.deepEqual(fromDoc(state.doc), [PAGE[4]]);
});

// Cells the reviewer could not transcribe (TXP-02, workbench-units-2): a fine nobody can read, merged
// across two columns, and a seal where the next one would be.
const MARKED = {
  kind: "table",
  caption: "",
  header_rows: 1,
  rows: [["Offence", "Fine", "Seal"], ["Hacking", "", ""], ["Fraud", "", ""]],
  spans: [[1, 1, 1, 2]],
  cell_states: { "1,1": "illegible", "2,1": "illegible", "2,2": "unsupported" },
};

// The cell at a row and column of the first table, as an editor position (for CellSelection).
function cellPos(doc, row, column) {
  let found = null;
  doc.descendants((node, pos) => {
    if (found !== null || node.type !== N.table) return found === null;
    const map = TableMap.get(node);
    found = pos + 1 + map.map[row * map.width + column];
    return false;
  });
  return found;
}

function cells(state, from, to = from) {
  return state.apply(state.tr.setSelection(CellSelection.create(state.doc, cellPos(state.doc, ...from), cellPos(state.doc, ...to))));
}

test("marked cells come back from the document unchanged, and are drawn hatched with their label", () => {
  assert.deepEqual(fromDoc(toDoc([MARKED])), [MARKED]);
  const merged = toDoc([MARKED]).child(0).child(1).child(1).child(1);
  assert.deepEqual(N.table_cell.spec.toDOM(merged), ["td", {
    colspan: 2, "data-state": "illegible", "data-label": "Illegible",
    title: "Merged cell as printed: 2 columns. Marked illegible: the words cannot be read on the page",
  }, 0]);
  const plain = toDoc([MARKED]).child(0).child(1).child(1).child(0);
  assert.deepEqual(N.table_cell.spec.toDOM(plain), ["td", {}, 0]);
  // A mark on a covered position, or not a mark, is not kept.
  const covered = { kind: "table", caption: "", header_rows: 0, rows: [["abc", ""]], spans: [[0, 0, 1, 2]], cell_states: { "0,1": "illegible" } };
  const { cell_states: _, ...unmarked } = covered;
  assert.deepEqual(fromDoc(toDoc([covered])), [unmarked]);
  assert.deepEqual(fromDoc(toDoc([{ ...unmarked, cell_states: { "0,0": "blank" } }])), [unmarked]);
});

test("cells are marked illegible or unsupported, at the cursor or across a selection, and cleared", () => {
  let state = stateOf([MARKED]);
  state = select(state, cellPos(state.doc, 2, 0) + 1); // "Fraud"
  assert.equal(cellStateAt(state), null);
  state = apply(state, commands.markIllegible).state;
  assert.equal(fromDoc(state.doc)[0].cell_states["2,0"], "illegible");
  assert.equal(cellStateAt(state), "illegible");
  assert.equal(commands.markIllegible(state), false); // already so
  assert.deepEqual(fromDoc(state.doc)[0].rows, MARKED.rows); // its words stay; approval says so
  state = cells(state, [2, 1], [2, 2]);
  assert.equal(cellStateAt(state), null); // illegible and unsupported
  state = apply(state, commands.markUnsupported).state;
  assert.deepEqual(fromDoc(state.doc)[0].cell_states, { "1,1": "illegible", "2,0": "illegible", "2,1": "unsupported", "2,2": "unsupported" });
  state = apply(state, commands.clearCellState).state;
  assert.deepEqual(fromDoc(state.doc)[0].cell_states, { "1,1": "illegible", "2,0": "illegible" });
  assert.equal(commands.clearCellState(state), false);
});

test("merging keeps a mark only when every cell merged has it; splitting gives each cell the mark", () => {
  let state = stateOf([{ kind: "table", caption: "", header_rows: 0, rows: [["a", ""], ["", ""]], cell_states: { "1,0": "illegible", "1,1": "illegible" } }]);
  state = apply(cells(state, [1, 0], [1, 1]), commands.mergeCells).state;
  assert.deepEqual(fromDoc(state.doc)[0].cell_states, { "1,0": "illegible" });
  assert.deepEqual(fromDoc(state.doc)[0].spans, [[1, 0, 1, 2]]);
  state = apply(state, commands.splitCell).state;
  assert.deepEqual(fromDoc(state.doc)[0].cell_states, { "1,0": "illegible", "1,1": "illegible" });
  state = apply(cells(state, [0, 1], [1, 1]), commands.mergeCells).state; // unmarked with marked
  assert.equal(fromDoc(state.doc)[0].cell_states["0,1"], undefined);
  state = apply(cells(stateOf([MARKED]), [2, 1], [2, 2]), commands.mergeCells).state; // two different marks
  assert.deepEqual(fromDoc(state.doc)[0].cell_states, { "1,1": "illegible" });
});

test("added rows and columns are unmarked; a deleted cell's mark goes with it", () => {
  let state = stateOf([MARKED]);
  state = select(state, cellPos(state.doc, 2, 2) + 1);
  state = apply(state, commands.addRowAfter).state;
  state = apply(state, commands.addColumnAfter).state;
  const table = fromDoc(state.doc)[0];
  assert.deepEqual(table.rows.map((row) => row.length), [4, 4, 4, 4]);
  assert.deepEqual(table.cell_states, MARKED.cell_states);
  state = select(state, cellPos(state.doc, 2, 0) + 1);
  state = apply(state, commands.deleteRow).state;
  assert.deepEqual(fromDoc(state.doc)[0].cell_states, { "1,1": "illegible" });
});

test("merging cells keeps every cell's words; splitting gives the positions back", () => {
  let state = stateOf([{ kind: "table", caption: "Rates", header_rows: 0, rows: [["From", "To"], ["0", "360,000"]] }]);
  const a = inBlock(state.doc, N.table_cell, 0) - 1, b = inBlock(state.doc, N.table_cell, 1) - 1;
  state = state.apply(state.tr.setSelection(CellSelection.create(state.doc, a, b)));
  state = apply(state, commands.mergeCells).state;
  assert.deepEqual(fromDoc(state.doc)[0], { kind: "table", caption: "Rates", header_rows: 0, rows: [["From To", ""], ["0", "360,000"]], spans: [[0, 0, 1, 2]] });
  state = apply(state, commands.splitCell).state;
  assert.deepEqual(fromDoc(state.doc)[0].rows, [["From To", ""], ["0", "360,000"]]);
  assert.equal(fromDoc(state.doc)[0].spans, undefined);
});

test("merging cells keeps each cell's formatting with its words", () => {
  const unit = {
    kind: "table", caption: "", header_rows: 0, rows: [["From", " 10 m2 "], ["0", "360,000"]],
    cell_marks: { "0,0": [{ type: "bold", start: 0, end: 4 }], "0,1": [{ type: "italic", start: 1, end: 3 }, { type: "superscript", start: 5, end: 6 }] },
  };
  let state = stateOf([unit]);
  const a = inBlock(state.doc, N.table_cell, 0) - 1, b = inBlock(state.doc, N.table_cell, 1) - 1;
  state = state.apply(state.tr.setSelection(CellSelection.create(state.doc, a, b)));
  state = apply(state, commands.mergeCells).state;
  const merged = fromDoc(state.doc)[0];
  assert.deepEqual(merged.rows, [["From 10 m2", ""], ["0", "360,000"]]);
  assert.deepEqual(merged.spans, [[0, 0, 1, 2]]);
  assert.deepEqual(merged.cell_marks, { "0,0": [{ type: "bold", start: 0, end: 4 }, { type: "italic", start: 5, end: 7 }, { type: "superscript", start: 9, end: 10 }] });
  state = apply(state, commands.splitCell).state;
  assert.deepEqual(fromDoc(state.doc)[0].cell_marks, merged.cell_marks); // the words stay in the first cell
});

test("a row that joins or leaves the header rows keeps its cells' formatting", () => {
  let state = stateOf([AREA_TABLE]);
  state = select(state, inBlock(state.doc, N.table_cell, 0, 1)); // first body row
  state = apply(state, commands.toggleHeaderRow).state;
  assert.deepEqual(fromDoc(state.doc), [{ ...AREA_TABLE, header_rows: 2 }]);
});

test("the header-row toggle moves the header boundary to the row under the cursor", () => {
  let state = stateOf([TAX_TABLE]);
  state = select(state, inBlock(state.doc, N.table_cell, 0, 1)); // first body row
  state = apply(state, commands.toggleHeaderRow).state;
  assert.equal(fromDoc(state.doc)[0].header_rows, 3);
  state = select(state, inBlock(state.doc, N.table_header, 0, 1)); // first row
  state = apply(state, commands.toggleHeaderRow).state;
  assert.equal(fromDoc(state.doc)[0].header_rows, 0);
  assert.equal(state.doc.child(0).child(1).child(0).child(0).type, N.table_cell);
});

test("Tab moves between cells and adds a row after the last one", () => {
  let state = stateOf([{ kind: "table", caption: "", header_rows: 0, rows: [["a", "b"]] }]);
  state = select(state, inBlock(state.doc, N.table_cell, 0, 1));
  state = press(state, "Tab");
  assert.equal(state.selection.$from.parent.textContent, "b");
  state = press(state, "Tab");
  assert.deepEqual(fromDoc(state.doc)[0].rows, [["a", "b"], ["", ""]]);
  assert.equal(state.selection.$from.parent.type, N.table_cell);
  state = press(state, "Shift-Tab");
  assert.equal(state.selection.$from.parent.textContent, "b");
});

test("a column added and removed leaves the merges consistent", () => {
  let state = stateOf([TAX_TABLE]);
  state = select(state, inBlock(state.doc, N.table_cell, 0, 1)); // "0"
  state = apply(state, commands.addColumnAfter).state;
  let table = fromDoc(state.doc)[0];
  assert.deepEqual(table.rows[0], ["Annual Taxable Income (RWF)", "", "", "Tax Rate"]);
  assert.deepEqual(table.spans, [[0, 0, 1, 3], [0, 3, 2, 1]]);
  state = select(state, inBlock(state.doc, N.table_cell, 1)); // the new, empty cell beside "0"
  state = apply(state, commands.deleteColumn).state;
  assert.deepEqual(fromDoc(state.doc)[0], TAX_TABLE);
});

test("a table inserted after the cursor has a header row and the cursor in its first cell", () => {
  let state = stateOf([PAGE[4]]);
  state = select(state, inWords(state.doc, 0, 3));
  state = apply(state, commands.insertTable).state;
  assert.deepEqual(fromDoc(state.doc)[1], { kind: "table", caption: "", header_rows: 1, rows: [["", ""], ["", ""]] });
  assert.equal(state.selection.$from.parent.type, N.table_header);
});

test("a paragraph is started below a table that ends the page, above one that begins it, and between two; the cursor goes in it", () => {
  // A gazette cover: its last unit is the table listing the Act, and the printer's imprint is printed below.
  const LIST = { kind: "table", caption: "", header_rows: 1, rows: [["Act No.", "Short Title", "Page"], ["13", "An Act", "A305-307"]] };
  const COVER = [{ kind: "paragraph", text: "The following is published as supplement to this Gazette :" }, LIST];
  const imprint = "Printed and Published by The Federal Government Printer, Lagos, Nigeria";
  let state = stateOf(COVER);
  state = select(state, inBlock(state.doc, N.table_cell, 2, 8)); // the end of the last cell
  state = apply(state, commands.addParagraphAfter).state;
  assert.equal(state.selection.$from.parent.type, N.body);
  state = state.apply(state.tr.insertText(imprint));
  assert.deepEqual(fromDoc(state.doc), [...COVER, { kind: "paragraph", text: imprint }]);

  // Above a table that begins the page, with cells selected.
  state = stateOf([LIST]);
  state = state.apply(state.tr.setSelection(CellSelection.create(state.doc, inBlock(state.doc, N.table_header, 0) - 1, inBlock(state.doc, N.table_header, 1) - 1)));
  state = apply(state, commands.addParagraphBefore).state;
  state = state.apply(state.tr.insertText("SCHEDULE"));
  assert.deepEqual(fromDoc(state.doc), [{ kind: "paragraph", text: "SCHEDULE" }, LIST]);

  // Between two tables, where no unit stands to press Enter in.
  state = stateOf([LIST, TAX_TABLE]);
  state = select(state, inBlock(state.doc, N.table_cell, 0));
  state = apply(state, commands.addParagraphAfter).state;
  state = state.apply(state.tr.insertText("between"));
  assert.deepEqual(fromDoc(state.doc), [LIST, { kind: "paragraph", text: "between" }, TAX_TABLE]);

  // Outside a table there is Enter: the commands do nothing.
  state = stateOf([PAGE[4]]);
  state = select(state, inWords(state.doc, 0, 3));
  assert.equal(apply(state, commands.addParagraphAfter).done, false);
  assert.equal(apply(state, commands.addParagraphBefore).done, false);
});

// --- pasting ------------------------------------------------------------------------------------------

test("plain text from a PDF: wrapped lines join; numbered lines and sentence ends start units", () => {
  const text = "1. The Minister may make\nregulations for the pur-\npose of this Act.\n(a) prescribing fees;\n(b) generally.\n\nA new paragraph";
  assert.deepEqual(unitsFromText(text, "list_item"), [
    { kind: "list_item", text: "1. The Minister may make regulations for the pur-pose of this Act." },
    { kind: "list_item", text: "(a) prescribing fees;" },
    { kind: "list_item", text: "(b) generally." },
    { kind: "list_item", text: "A new paragraph" },
  ]);
  assert.deepEqual(unitsFromText("CHAPTER ONE\nGENERAL PROVISIONS", "heading"), [{ kind: "heading", text: "CHAPTER ONE GENERAL PROVISIONS" }]);
});

test("several units pasted mid-unit: words before and after the cursor frame them, notes stay", () => {
  let state = stateOf([{ kind: "paragraph", text: "Before after", notes: ["Note"] }]);
  state = select(state, inWords(state.doc, 0, 7));
  const blocks = [{ kind: "paragraph", text: "one", marks: [{ type: "bold", start: 0, end: 3 }] }, { kind: "heading", text: "two" }, { kind: "paragraph", text: "three " }].map((u) => unitNode(u));
  state = state.apply(pasteUnits(state, blocks));
  assert.deepEqual(fromDoc(state.doc), [
    { kind: "paragraph", text: "Before one", marks: [{ type: "bold", start: 7, end: 10 }], notes: ["Note"] },
    { kind: "heading", text: "two" },
    { kind: "paragraph", text: "three after" },
  ]);
  assert.equal(state.selection.from, inWords(state.doc, 2, 6));
});

test("a table pasted at the start of an empty unit takes its place", () => {
  let state = stateOf([{ kind: "paragraph", text: "" }, PAGE[4]]);
  state = select(state, inWords(state.doc, 0));
  state = state.apply(pasteUnits(state, [unitNode(TAX_TABLE)]));
  assert.deepEqual(fromDoc(state.doc), [TAX_TABLE, PAGE[4]]);
});

// A header cell with a word cut short and bold on its first word; a body cell with a misread number.
const INCOME = {
  kind: "table",
  caption: "Rates",
  header_rows: 1,
  rows: [["Annual Taxable Inc (RWF)", "Rate"], ["0 to 36O,OOO RWF", "0%"]],
  cell_marks: { "0,0": [{ type: "bold", start: 0, end: 6 }] },
};

test("words pasted from outside at a cursor in a cell go in there; the rest of the cell and its formatting stay", () => {
  let state = stateOf([INCOME]);
  state = select(state, inBlock(state.doc, N.table_header, 0, 18)); // after "Inc"
  state = paste(state, parsedInCell("ome"), { "text/plain": "ome" });
  assert.deepEqual(fromDoc(state.doc), [{ ...INCOME, rows: [["Annual Taxable Income (RWF)", "Rate"], INCOME.rows[1]] }]);
  assert.equal(state.selection.from, inBlock(state.doc, N.table_header, 0, 21));
});

test("lines pasted over words in a cell go in on one line, in that cell, not across the row", () => {
  let state = stateOf([INCOME]);
  state = select(state, inBlock(state.doc, N.table_cell, 0), inBlock(state.doc, N.table_cell, 0, 12)); // "0 to 36O,OOO"
  state = paste(state, parsedInCell("0 to", "360,000"), { "text/plain": "0 to\n360,000" });
  assert.deepEqual(fromDoc(state.doc), [{ ...INCOME, rows: [INCOME.rows[0], ["0 to 360,000 RWF", "0%"]] }]);
});

test("HTML paragraphs pasted into a cell are words with their formatting, which the table plugin leaves to the page's paste", () => {
  let state = stateOf([INCOME]);
  state = select(state, inBlock(state.doc, N.table_cell, 0, 12)); // before " RWF"
  // <p><b>Annual</b> income</p><p>in m<sup>2</sup></p>, as the clipboard parser reads it into a cell.
  // The page's paste then reads the words from the HTML itself (unitsFromHTML, which needs a browser).
  const slice = transformed(state, parsedInCell(formatted("Annual income", [{ type: "bold", start: 0, end: 6 }]), formatted("in m2", [{ type: "superscript", start: 4, end: 5 }])));
  assert.deepEqual(slice.content.content.map((n) => [n.text, n.marks.map((m) => m.type.name)]), [["Annual", ["strong"]], [" income in m", []], ["2", ["sup"]]]);
  assert.equal(tablePaste({ state, dispatch: () => assert.fail("the table plugin pasted cells") }, null, slice), false);
});

test("cells copied from the page, and words pasted over selected cells, still go in as cells", () => {
  const state = stateOf([{ kind: "table", caption: "", header_rows: 0, rows: [["a", "b"], ["c", "d"]] }]);
  const a = inBlock(state.doc, N.table_cell, 0) - 1, b = inBlock(state.doc, N.table_cell, 1) - 1;
  const copied = CellSelection.create(state.doc, a, b).content(); // a row of two cells, as the clipboard gives it back
  let pasted = paste(select(state, inBlock(state.doc, N.table_cell, 2, 1)), copied); // cursor in "c"
  assert.deepEqual(fromDoc(pasted.doc)[0].rows, [["a", "b"], ["a", "b"]]);
  pasted = paste(state.apply(state.tr.setSelection(CellSelection.create(state.doc, a, b))), parsedInCell("x"), { "text/plain": "x" });
  assert.deepEqual(fromDoc(pasted.doc)[0].rows, [["x", "x"], ["c", "d"]]);
});

// A cell printed on two lines (two parties, one under the other) comes from the reading with a line
// break in it, and the published text keeps it. ProseMirror reads typed changes back from the page
// with a node type's own white-space rule: "pre" keeps line breaks, the default turns each into a
// space. With the default, a letter typed anywhere in such a cell joined its lines (review run of
// 2026-11-17). There is no page here to type on, so the rule itself is checked, and that a cell
// keeps its lines through the editor and through a change made in it.
test("a cell keeps the line breaks it holds, in the editor and when words are put in", () => {
  assert.equal(N.table_cell.whitespace, "pre");
  assert.equal(N.table_header.whitespace, "pre");
  const parties = { kind: "table", caption: "", header_rows: 1, rows: [["Between", "And"], ["A. B. Ltd\nC. D.", "The Bank Plc"]] };
  let state = stateOf([parties]);
  assert.deepEqual(fromDoc(state.doc)[0].rows, parties.rows);
  state = select(state, inBlock(state.doc, N.table_cell, 0));
  state = state.apply(state.tr.insertText("1. "));
  assert.deepEqual(fromDoc(state.doc)[0].rows[1], ["1. A. B. Ltd\nC. D.", "The Bank Plc"]);
});

test("a table pasted from another site has each cell's words on one line; one copied from the page keeps its lines", () => {
  const state = stateOf([{ kind: "table", caption: "", header_rows: 0, rows: [["a", "b"], ["A. B. Ltd\nC. D.", "d"]] }]);
  const html = state.plugins.find((plugin) => plugin.props.transformPastedHTML).props.transformPastedHTML;
  const a = inBlock(state.doc, N.table_cell, 0) - 1, b = inBlock(state.doc, N.table_cell, 1) - 1;
  const top = state.apply(state.tr.setSelection(CellSelection.create(state.doc, a, b)));
  // As the clipboard parser now reads `<td>\n      Offence\n    </td>`: the HTML's own line breaks and indentation.
  const outside = new Slice(Fragment.from([N.table_cell.create(null, schema.text("\n      Offence  and\n      fine\n    ")), N.table_cell.create(null, schema.text("N5m"))]), 0, 0);
  html("<table><tr><td>\n      Offence  and\n      fine\n    </td><td>N5m</td></tr></table>");
  assert.deepEqual(fromDoc(paste(top, outside).doc)[0].rows[0], ["Offence and fine", "N5m"]);
  // Cells copied here: ProseMirror marks its own copies, and their lines are theirs.
  const c = inBlock(state.doc, N.table_cell, 2) - 1, d = inBlock(state.doc, N.table_cell, 3) - 1;
  const copied = CellSelection.create(state.doc, c, d).content();
  html('<table data-pm-slice="0 0 []"><tr><td>A. B. Ltd\nC. D.</td><td>d</td></tr></table>');
  assert.deepEqual(fromDoc(paste(top, copied).doc)[0].rows[0], ["A. B. Ltd\nC. D.", "d"]);
  // The mark is read once: a later paste that brings no HTML (plain text, a drag within the page) is not taken for outside.
  html("<p>from a website</p>");
  transformed(state, Slice.empty);
  assert.deepEqual(fromDoc(paste(top, copied).doc)[0].rows[0], ["A. B. Ltd\nC. D.", "d"]);
});

// Spaces where pasted words meet the words around them. The plain text is what the page's paste
// reads; the clipboard parser's slice only matters in a cell (wordsForCell).
const TAX = { kind: "paragraph", text: "Small enterprises must pay tax.", notes: ["Lump sum for enterprises"] };
const pasteText = (state, text, slice = Slice.empty) => paste(state, slice, { "text/plain": text });

test("words pasted mid-words keep the space the copied text had at either end, never two", () => {
  const state = stateOf([TAX]);
  const beforeTax = select(state, inWords(state.doc, 0, 27));
  let pasted = pasteText(beforeTax, "a lumpsum ");
  assert.equal(fromDoc(pasted.doc)[0].text, "Small enterprises must pay a lumpsum tax.");
  assert.equal(pasted.selection.from, inWords(pasted.doc, 0, 37)); // before "tax."
  pasted = pasteText(beforeTax, " a lumpsum\n"); // a line break at the end is a space too
  assert.equal(fromDoc(pasted.doc)[0].text, "Small enterprises must pay a lumpsum tax.");
  const afterPay = select(state, inWords(state.doc, 0, 26)); // after "pay", before the space
  for (const copied of [" a lumpsum ", "a lumpsum "]) {
    // Copied as whole words (a space at an end, as a double-click takes a word on Windows): they
    // never run into "pay", wherever the space is.
    pasted = pasteText(afterPay, copied);
    assert.equal(fromDoc(pasted.doc)[0].text, "Small enterprises must pay a lumpsum tax.");
  }
  // Over selected words: "must pay" -> "shall pay"
  pasted = pasteText(select(state, inWords(state.doc, 0, 18), inWords(state.doc, 0, 22)), " shall ");
  assert.equal(fromDoc(pasted.doc)[0].text, "Small enterprises shall pay tax.");
});

test("words copied without a space at either end join the words they touch (a word cut short is completed); with one, never", () => {
  let state = stateOf([{ kind: "paragraph", text: "Taxable Inc of enterprises" }]);
  state = pasteText(select(state, inWords(state.doc, 0, 11)), "ome"); // after "Inc", before the space
  state = pasteText(select(state, inWords(state.doc, 0, 17)), "small "); // after "of", before the space
  assert.equal(fromDoc(state.doc)[0].text, "Taxable Income of small enterprises");
});

test("a space at the ends of pasted words never goes at the start or end of a unit's words", () => {
  let state = stateOf([{ kind: "paragraph", text: "enterprises must pay tax" }, { kind: "paragraph", marker: "6.", text: "Commission shall have powers" }]);
  state = pasteText(select(state, inWords(state.doc, 0)), " Small ");
  state = pasteText(select(state, inWords(state.doc, 0, 30)), " in full. ");
  assert.equal(state.doc.child(0).firstChild.textContent, "Small enterprises must pay tax in full.");
  state = pasteText(select(state, inWords(state.doc, 1)), " The "); // after a number chip
  assert.equal(state.doc.child(1).firstChild.textContent, "The Commission shall have powers");
});

test("lines pasted mid-words: the words after the cursor end the last one, with the space it had", () => {
  const state = stateOf([{ kind: "paragraph", text: "Before after" }]);
  let pasted = pasteText(select(state, inWords(state.doc, 0, 7)), "one.\nTwo ");
  assert.deepEqual(fromDoc(pasted.doc).map((u) => u.text), ["Before one.", "Two after"]);
  assert.equal(pasted.selection.from, inWords(pasted.doc, 1, 4)); // before "after"
  pasted = pasteText(select(state, inWords(state.doc, 0, 6)), " one.\nTwo "); // before the space
  assert.deepEqual(pasted.doc.content.content.map((u) => u.firstChild.textContent), ["Before one.", "Two after"]);
});

test("words pasted mid-words in a cell keep their spaces; none at the start or end of the cell", () => {
  let state = stateOf([{ kind: "table", caption: "", header_rows: 1, rows: [["Band", "Rate"], ["Up to 360,000", "0%"]] }]);
  state = pasteText(select(state, inBlock(state.doc, N.table_header, 1)), "New ", parsedInCell("New "));
  state = pasteText(select(state, inBlock(state.doc, N.table_cell, 0, 6)), " RWF ", parsedInCell(" RWF ")); // before "360,000"
  state = pasteText(select(state, inBlock(state.doc, N.table_header, 0, 4)), " of income ", parsedInCell(" of income "));
  assert.deepEqual(fromDoc(state.doc)[0].rows, [["Band of income", "New Rate"], ["Up to RWF 360,000", "0%"]]);
});

test("words pasted mid-words in the caption and in a margin note keep their spaces", () => {
  let state = stateOf([{ kind: "table", caption: "Rate of tax", header_rows: 0, rows: [["0%"]] }, TAX, { kind: "paragraph", text: "Words", notes: ["Powers of the Commis"] }]);
  state = pasteText(select(state, inBlock(state.doc, N.table_caption)), "New ");
  state = pasteText(select(state, inBlock(state.doc, N.table_caption, 0, 12)), "income "); // before "tax"
  state = pasteText(select(state, inBlock(state.doc, N.note, 0, 13)), "small "); // before "enterprises"
  state = pasteText(select(state, inBlock(state.doc, N.note, 0, 0)), " Tax: ");
  state = pasteText(select(state, inBlock(state.doc, N.note, 0, 35)), " of 3% "); // at the end
  state = pasteText(select(state, inBlock(state.doc, N.note, 1, 20)), "sion"); // a word cut short
  state = pasteText(select(state, inBlock(state.doc, N.note, 1, 13)), "Electoral "); // after "the", before the space
  const [table, , other] = fromDoc(state.doc);
  assert.equal(table.caption, "New Rate of income tax");
  assert.equal(state.doc.child(1).child(1).textContent, "Tax: Lump sum for small enterprises of 3%");
  assert.deepEqual(other.notes, ["Powers of the Electoral Commission"]);
});

test("words copied from the page keep their spaces where they go in, never two; a space between underlined words is underlined", () => {
  const state = stateOf([
    { kind: "paragraph", text: "Small enterprises must pay tax." },
    { kind: "paragraph", text: "They pay a lumpsum tax under the Revised Laws.", marks: [{ type: "underline", start: 33, end: 45 }] },
    { kind: "paragraph", text: "the Income Tax Act applies", marks: [{ type: "underline", start: 4, end: 18 }] },
  ]);
  const copy = (index, from, to) => {
    const content = TextSelection.create(state.doc, inWords(state.doc, index, from), inWords(state.doc, index, to)).content();
    return { content, clipboard: { "text/html": '<div data-pm-slice="1 1 []"></div>', "text/plain": content.content.textBetween(0, content.content.size, "\n\n") } };
  };
  const lumpsum = copy(1, 10, 19); // " lumpsum "
  let pasted = paste(select(state, inWords(state.doc, 0, 27)), lumpsum.content, lumpsum.clipboard);
  assert.equal(fromDoc(pasted.doc)[0].text, "Small enterprises must pay lumpsum tax.");
  const revised = copy(1, 33, 41); // "Revised " underlined
  pasted = paste(select(state, inWords(state.doc, 2, 15)), revised.content, revised.clipboard); // before "Act"
  assert.deepEqual(fromDoc(pasted.doc)[2], { kind: "paragraph", text: "the Income Tax Revised Act applies", marks: [{ type: "underline", start: 4, end: 26 }] });
});

// --- find and replace ---------------------------------------------------------------------------------

test("find counts matches in words, notes and cells; replace keeps the formatting", () => {
  let state = stateOf([
    { kind: "paragraph", text: "The Tax is due; tax rates vary.", marks: [{ type: "bold", start: 4, end: 7 }], notes: ["Tax"] },
    { kind: "table", caption: "", header_rows: 0, rows: [["Taxes", "tax"]] },
  ]);
  state = state.apply(state.tr.setMeta(findKey, { query: "tax", options: { wholeWord: true } }));
  assert.equal(findKey.getState(state).matches.length, 4);
  state = apply(state, commands.replaceAll("Levy")).state;
  const [unit, table] = fromDoc(state.doc);
  assert.equal(unit.text, "The Levy is due; Levy rates vary.");
  assert.deepEqual(unit.marks, [{ type: "bold", start: 4, end: 8 }]);
  assert.deepEqual(unit.notes, ["Levy"]);
  assert.deepEqual(table.rows, [["Taxes", "Levy"]]);
});

test("replace in a cell keeps the formatting of the words it replaces", () => {
  let state = stateOf([{ kind: "table", caption: "", header_rows: 0, rows: [["Area in m2"]], cell_marks: { "0,0": [{ type: "bold", start: 0, end: 4 }] } }]);
  state = state.apply(state.tr.setMeta(findKey, { query: "Area", options: {} }));
  state = apply(state, commands.replaceAll("Floor area")).state;
  assert.deepEqual(fromDoc(state.doc)[0].cell_marks, { "0,0": [{ type: "bold", start: 0, end: 10 }] });
});

test("words pasted into a cell keep their formatting; into a margin note they are plain", () => {
  const blocks = [unitNode({ kind: "paragraph", marker: "6.", text: "Area  in m2", marks: [{ type: "bold", start: 0, end: 4 }, { type: "superscript", start: 10, end: 11 }] })];
  const words = pastedWords(blocks, N.table_cell);
  assert.deepEqual(words.content.map((n) => [n.text, n.marks.map((m) => m.type.name)]), [["6. ", []], ["Area", ["strong"]], [" in m", []], ["2", ["sup"]]]);
  const plain = pastedWords([...blocks, unitNode({ kind: "paragraph", text: "next", notes: ["note"] })], N.note);
  assert.deepEqual(plain.content.map((n) => [n.text, n.marks.length]), [["6. Area in m2 next note", 0]]);
});

test("a match never runs across a number chip", () => {
  let state = stateOf([{ kind: "paragraph", text: "the", marker: "1." }]);
  state = state.apply(state.tr.setMeta(findKey, { query: "1.the", options: {} }));
  assert.equal(findKey.getState(state).matches.length, 0);
});

test("a node selection of a number chip has no formatting to apply", () => {
  let state = stateOf([PAGE[1]]);
  state = state.apply(state.tr.setSelection(NodeSelection.create(state.doc, inWords(state.doc, 0) - 1)));
  assert.equal(apply(state, commands.mark("strong")).done, false);
});

test("words pasted straight after a full stop get a space", () => {
  let state = stateOf([{ kind: "paragraph", text: "The end." }]);
  state = select(state, inWords(state.doc, 0, 8));
  state = state.apply(pasteUnits(state, [unitNode({ kind: "paragraph", text: "More words" })]));
  assert.equal(fromDoc(state.doc)[0].text, "The end. More words");
  state = select(state, inWords(state.doc, 0, 2));
  state = state.apply(pasteUnits(state, [unitNode({ kind: "paragraph", text: "x" })]));
  assert.equal(fromDoc(state.doc)[0].text, "Thxe end. More words");
});

test("a number chip pasted into words becomes words; at the start of an empty unit it stays a chip", () => {
  let state = stateOf([{ kind: "paragraph", text: "fees;" }, { kind: "paragraph", text: "" }]);
  state = select(state, inWords(state.doc, 0, 5));
  state = state.apply(pasteUnits(state, [unitNode({ kind: "paragraph", text: "The Commission", marker: "6." })]));
  assert.equal(fromDoc(state.doc)[0].text, "fees; 6. The Commission");
  assert.equal(fromDoc(state.doc)[0].marker, undefined);
  state = select(state, inWords(state.doc, 1));
  state = state.apply(pasteUnits(state, [unitNode({ kind: "paragraph", text: "The Commission", marker: "6." })]));
  assert.deepEqual(fromDoc(state.doc)[1], { kind: "paragraph", text: "The Commission", marker: "6." });
});

// --- findings 2026-11-16, item 26 ----------------------------------------------------------------------

test("a copied numbered unit pasted inside another unit keeps its number, as words", () => {
  let state = stateOf([{ kind: "paragraph", text: "The levy is due.", marker: "1." }]);
  state = select(state, inWords(state.doc, 0, 11));
  const copied = new Slice(Fragment.from(unitNode({ kind: "paragraph", text: "A fee is paid", marker: "2." })), 2, 2);
  state = paste(state, copied, { "text/html": '<p data-pm-slice="2 2 []">2. A fee is paid</p>' });
  const [unit] = fromDoc(state.doc);
  assert.equal(unit.marker, "1.");
  assert.match(unit.text, /2\. A fee is paid/); // the second number is kept, as words
});

const registerText = "1. Accounts prepared under section 198 of this Act.";
const registerFlag = {
  id: "ref", severity: "high", kind: "differs", primary: "198", tokens: [4, 5],
  checks: { mineru: "199", azure: "199" },
};

test("a legacy flag one word early highlights 198, not section", () => {
  const units = [{ kind: "paragraph", text: registerText, notes: ["Accounts"] }];
  const { doc } = stateOf(units);
  const [hit] = initialDecorations(doc, [registerFlag], units, units).find();
  assert.equal(doc.textBetween(hit.from, hit.to), "198");
});

test("a stale flag cannot guess between repeated words, jump to a note or replace an unrelated word", () => {
  for (const text of ["1. See also 198 section 198", "1. See also the section", "1. See 198 in section 9 today"]) {
    const units = [{ kind: "paragraph", text, notes: ["198"] }];
    assert.equal(initialDecorations(stateOf(units).doc, [registerFlag], units, units).find().length, 0);
  }
});

function flaggedPage(flags, units = [{ kind: "paragraph", text: registerText, notes: ["Accounts"] }], visible) {
  const plugin = flagPlugin(flags, units, units, undefined, visible);
  let state = EditorState.create({ doc: toDoc(units), plugins: plugins([plugin]) });
  const dispatch = tr => {
    state = state.apply(tr);
    return readingChanges(tr);
  };
  return {
    get state() { return state; },
    words: () => fromDoc(state.doc)[0].text,
    highlights: () => plugin.getState(state).find().map(d => state.doc.textBetween(d.from, d.to)),
    accept: (id, words, reader) => dispatch(readingTransaction(state, id, words, reader)),
    resolve: (ids, resolution) => dispatch(resolutionTransaction(state, ids, resolution)),
    command(command) {
      let decisions;
      assert.ok(command(state, tr => { decisions = dispatch(tr); }));
      return decisions;
    },
    type: (pos, text, to) => dispatch(state.tr.insertText(text, pos, to)),
  };
}

test("accept, undo and redo keep the highlighted words and the review decision together", () => {
  for (const [reader, positions] of [["mineru", [4, 5]], ["azure", [5, 6]]]) {
    const page = flaggedPage([{ ...registerFlag, tokens: positions }]);
    const resolved = [{ id: "ref", resolution: { decision: "use_check", reader, note: "" } }];
    assert.deepEqual(page.accept("ref", "199", reader), resolved);
    assert.equal(page.words(), registerText.replace("198", "199"));
    assert.deepEqual(page.highlights(), []);
    assert.deepEqual(page.command(commands.undo), [{ id: "ref", resolution: null }]);
    assert.equal(page.words(), registerText);
    assert.deepEqual(page.highlights(), ["198"]);
    assert.deepEqual(page.command(commands.redo), resolved);
    assert.equal(page.words(), registerText.replace("198", "199"));
    assert.deepEqual(page.highlights(), []);
  }
});

test("a reading is independent of nearby typing and other flag decisions", () => {
  const other = { ...registerFlag, id: "verb", tokens: [2, 3], primary: "prepared" };
  const page = flaggedPage([registerFlag, other]);
  page.accept("verb", "reported", "azure");
  page.accept("ref", "199", "mineru");
  const after = inWords(page.state.doc, 0, page.words().indexOf("199") + 3);
  page.type(after, "a");
  assert.deepEqual(page.command(commands.undo), []);
  assert.deepEqual(page.highlights(), []);
  assert.deepEqual(page.command(commands.undo), [{ id: "ref", resolution: null }]);
  assert.deepEqual(page.highlights(), ["198"]);
  assert.deepEqual(page.command(commands.undo), [{ id: "verb", resolution: null }]);
  assert.deepEqual(page.highlights(), ["prepared", "198"]);
  assert.equal(page.words(), registerText);
});

test("undo reopens a manual correction before it can restore the disputed text", () => {
  const page = flaggedPage([registerFlag]);
  const start = inWords(page.state.doc, 0, registerText.indexOf("198"));
  const resolution = { decision: "edited", reader: "", note: "" };
  page.type(start, "199", start + 3);
  assert.deepEqual(page.resolve(["ref"], resolution), [{ id: "ref", resolution }]);
  assert.deepEqual(page.highlights(), []);
  assert.deepEqual(page.command(commands.undo), [{ id: "ref", resolution: null }]);
  assert.deepEqual(page.highlights(), ["199"]);
  assert.deepEqual(page.command(commands.undo), []);
  assert.equal(page.words(), registerText);
  assert.deepEqual(page.highlights(), ["198"]);
  assert.deepEqual(page.command(commands.redo), []);
  assert.deepEqual(page.command(commands.redo), [{ id: "ref", resolution }]);
  assert.equal(page.words(), registerText.replace("198", "199"));
  assert.deepEqual(page.highlights(), []);
});

test("keeping or dismissing after Undo cannot redo an abandoned suggestion", () => {
  for (const decision of ["keep", "dismissed"]) {
    const page = flaggedPage([registerFlag]);
    page.accept("ref", "199", "mineru");
    page.command(commands.undo);
    const resolution = { decision, reader: "", note: "" };
    page.resolve(["ref"], resolution);
    assert.equal(commands.redo(page.state), false);
    assert.equal(page.words(), registerText);
    assert.deepEqual(page.command(commands.undo), [{ id: "ref", resolution: null }]);
    assert.deepEqual(page.highlights(), ["198"]);
    assert.deepEqual(page.command(commands.redo), [{ id: "ref", resolution }]);
  }
});

test("manual decisions work without highlights and a batch undoes in one step", () => {
  const page = flaggedPage([registerFlag]);
  const resolution = { decision: "keep", reader: "", note: "punctuation only" };
  const batch = ["ref", "hidden"];
  const changes = batch.map(id => ({ id, resolution }));
  assert.deepEqual(page.resolve(batch, resolution), changes);
  assert.deepEqual(page.highlights(), []);
  assert.deepEqual(page.command(commands.undo), [
    { id: "hidden", resolution: null }, { id: "ref", resolution: null },
  ]);
  assert.deepEqual(page.highlights(), ["198"]);
  assert.deepEqual(page.command(commands.redo), changes);
  assert.deepEqual(page.highlights(), []);
});

test("one-click replacement rechecks a mapped highlight after the user edits its words", () => {
  const page = flaggedPage([registerFlag]);
  page.type(inWords(page.state.doc, 0, registerText.indexOf("198") + 1), "0");
  assert.deepEqual(page.highlights(), ["1098"]);
  assert.ok(readingTransaction(page.state, "ref", "199", "mineru") === null);
});

test("a disagreement spanning a number chip and text cannot replace just the chip", () => {
  const units = [{ kind: "paragraph", marker: "1.", text: "198 requests." }];
  for (const [tokens, primary] of [[[0, 2], "1. 198"], [[0, 1], "198"], [[0, 0], "198"]]) {
    const page = flaggedPage([{ ...registerFlag, tokens, primary }], units);
    assert.ok(readingTransaction(page.state, "ref", "199", "mineru") === null);
    assert.deepEqual(fromDoc(page.state.doc), units);
  }
});

test("a number-only disagreement updates the chip, preserves the words and undoes cleanly", () => {
  const units = [{ kind: "paragraph", marker: "1.", marker_source: ["azure"], text: "198 requests." }];
  const page = flaggedPage([{ ...registerFlag, tokens: [0, 1], primary: "1." }], units);
  assert.ok(readingTransaction(page.state, "ref", "2. 199", "azure") === null);
  page.accept("ref", "2.", "azure");
  assert.deepEqual(fromDoc(page.state.doc), [{ kind: "paragraph", marker: "2.", text: "198 requests." }]);
  page.command(commands.undo);
  assert.deepEqual(fromDoc(page.state.doc), units);
  assert.equal(page.highlights().length, 1);
  page.command(commands.redo);
  assert.equal(fromDoc(page.state.doc)[0].marker, "2.");
});

test("do not offer half a reader's replacement when another reader splits the disagreement", () => {
  const units = [{ kind: "paragraph", marker: "1.", text: "198 requests." }];
  // Azure reads "199 requests.". MinerU changes either just the marker or just
  // the first word, so the shared disagreement is split into two flags.
  for (const number of [true, false]) {
    const chip = { ...registerFlag, id: "chip", primary: "1.", tokens: [0, 1],
      checks: number ? { azure: "199", mineru: "2." } : { azure: "199" } };
    const text = { ...registerFlag, tokens: [1, 2], kind: number ? "only_in_primary" : "differs",
      checks: number ? { azure: "" } : { azure: "", mineru: "199" } };
    const flags = number ? [chip, text] : [text, chip];
    for (const visible of [() => true, f => f === flags[0]]) {
      const page = flaggedPage(flags, units, visible);
      assert.ok(readingTransaction(page.state, "chip", "199", "azure") === null);
      assert.ok(readingTransaction(page.state, "ref", "", "azure") === null);
      assert.deepEqual(fromDoc(page.state.doc), units);
      page.accept(flags[0].id, flags[0].checks.mineru, "mineru");
      assert.deepEqual(fromDoc(page.state.doc), [{ kind: "paragraph",
        marker: number ? "2." : "1.", text: number ? "198 requests." : "199 requests." }]);
      page.command(commands.undo);
      assert.deepEqual(fromDoc(page.state.doc), units);
    }
  }
});

test("a real intervening word separates a reader's choices, a dot leader does not", () => {
  const chip = { ...registerFlag, id: "chip", primary: "1.", tokens: [0, 1], checks: { azure: "199." } };
  const body = { ...registerFlag, tokens: [2, 3], checks: { azure: "", mineru: "199" } };
  for (const word of ["Section", "…", "‥", "︙", "．．", "＿"]) {
    const units = [{ kind: "paragraph", marker: "1.", text: word + " 198 requests." }];
    const page = flaggedPage([body, chip], units);
    assert.equal(Boolean(readingTransaction(page.state, "ref", "", "azure")), word === "Section");
    assert.equal(Boolean(readingTransaction(page.state, "chip", "199.", "azure")), word === "Section");
    assert.ok(readingTransaction(page.state, "ref", "199", "mineru"));
  }
});

test("a replacement for a structured number must itself be a printed number", () => {
  const units = [{ kind: "paragraph", marker: "1.", text: "198 requests." }];
  for (const words of ["See", "Article", "199", "2. See", "1. (ii)", "…", "(longword)", "a)"]) {
    const flag = { ...registerFlag, primary: "1.", tokens: [0, 1], checks: { azure: words } };
    const page = flaggedPage([flag], units);
    assert.ok(readingTransaction(page.state, "ref", words, "azure") === null, words);
    assert.deepEqual(fromDoc(page.state.doc), units);
  }
  for (const words of ["2.", "12A.", "(ii)", "(a)", "(12B)", "2.—(1)", "٣."]) {
    const flag = { ...registerFlag, primary: "1.", tokens: [0, 1], checks: { azure: words } };
    const page = flaggedPage([flag], units);
    page.accept("ref", words, "azure");
    assert.deepEqual(fromDoc(page.state.doc), [{ ...units[0], marker: words }]);
  }
});

test("a third reader cannot insert a competing number missed by marker restoration", () => {
  // The third check reads '3. … Margin 198 requests.'. The layout parser
  // misses its number while the text comparison discards the filler.
  for (const [previous, at] of [
    [{ kind: "heading", text: "Margin" }, 0],
    [{ kind: "paragraph", text: "Section ends here.", notes: ["Margin"] }, 3],
  ]) {
    const units = [previous, { kind: "list_item", text: "198 requests." }];
    const conflict = { ...registerFlag, id: "chip", kind: "marker_conflict", tokens: [0, 0],
      primary: units[1].text, checks: { azure: "1.", mineru: "2." } };
    for (const ocr of ["3.", "３.", "3", "3. Margin"]) {
      const gap = { ...conflict, id: "gap", kind: "missing_from_primary", tokens: [at, at],
        primary: "", checks: { ...conflict.checks, ocr } };
      const page = flaggedPage([gap, conflict], units);
      assert.ok(readingTransaction(page.state, "gap", ocr, "ocr") === null);
      page.accept("chip", "2.", "mineru");
      assert.ok(readingTransaction(page.state, "gap", ocr, "ocr") === null);
      assert.deepEqual(fromDoc(page.state.doc), [previous, { ...units[1], marker: "2." }]);
      const hidden = flaggedPage([gap, conflict], units, f => f === gap);
      assert.ok(readingTransaction(hidden.state, "gap", ocr, "ocr") === null);
    }
  }
});

test("a gap or replacement cannot duplicate a number the readers already restored", () => {
  // Both checks read "On 1. Margin 198 requests." The layout parser has
  // restored the marker, but the text comparison reports the move as well.
  for (const replace of [false, true]) {
    const units = [{ kind: "heading", text: replace ? "Old Margin" : "Margin" },
      { kind: "list_item", text: "198 requests.", marker: "1.", marker_source: ["azure", "mineru"] }];
    const reading = { ...registerFlag, kind: replace ? "differs" : "missing_from_primary",
      tokens: [0, replace ? 1 : 0], primary: replace ? "Old" : "", checks: { azure: "On 1.", mineru: "On 1." } };
    const moved = { ...registerFlag, id: "move", kind: "moved", severity: "low", tokens: replace ? [2, 3] : [1, 2],
      primary: "1.", checks: { azure: "", mineru: "" } };
    for (const visible of [() => true, f => f === reading]) {
      const page = flaggedPage([reading, moved], units, visible);
      assert.ok(readingTransaction(page.state, "ref", "On 1.", "azure") === null);
      assert.ok(readingTransaction(page.state, "move", "", "azure") === null);
      assert.deepEqual(fromDoc(page.state.doc), units);
    }
  }
});

test("a comparison cannot remove a printed number that a reader placed elsewhere", () => {
  // Azure reads '1. Margin 198 requests.' while another reader omits the
  // number. The comparison calls both of these empty checks on the chip.
  for (const sources of [null, ["azure"], ["azure", "mineru"]]) {
    const marker = { kind: "list_item", marker: "1.", text: "198 requests." };
    if (sources) marker.marker_source = sources;
    const units = [{ kind: "heading", text: "Margin" }, marker];
    const checks = { azure: "", mineru: "" };
    if (sources?.length === 2) checks.ocr = "";
    const flag = { ...registerFlag, kind: "only_in_primary", tokens: [1, 2], primary: "1.", checks };
    const page = flaggedPage([flag], units);
    for (const reader of Object.keys(checks)) {
      assert.ok(readingTransaction(page.state, "ref", "", reader) === null);
    }
    assert.deepEqual(fromDoc(page.state.doc), units);
    assert.equal(page.highlights().length, 1);
  }
});

test("a displaced number in a replacement reserves competing readings for manual review", () => {
  for (const [previous, at] of [
    [{ kind: "heading", text: "Old Margin" }, 0],
    [{ kind: "paragraph", text: "Here.", notes: ["Old Margin"] }, 1],
  ]) {
    for (const restored of [false, true]) {
      const item = { kind: "list_item", text: "198 requests." };
      if (restored) Object.assign(item, { marker: "1.", marker_source: ["azure", "mineru"] });
      const units = [previous, item];
      const conflict = { ...registerFlag, id: "chip", kind: "marker_conflict", tokens: [0, 0],
        primary: item.text, checks: { azure: "1.", mineru: "2." } };
      for (const ocr of ["3", "3.", "3.\uFEFF", "３", "٣", "3 .", "(iii)"]) {
        const reading = { ...registerFlag, tokens: [at, at + 1], primary: "Old",
          checks: { azure: "1.", mineru: restored ? "1." : "2.", ocr } };
        const flags = restored ? [reading] : [conflict, reading];
        const page = flaggedPage(flags, units);
        if (!restored) page.accept("chip", "2.", "mineru");
        for (const state of [page.state, flaggedPage(flags, units, f => f === reading).state]) {
          for (const [reader, words] of Object.entries(reading.checks)) {
            assert.ok(readingTransaction(state, "ref", words, reader) === null, words);
          }
        }
        assert.deepEqual(fromDoc(page.state.doc), [previous, restored ? item : { ...item, marker: "2." }]);
      }
    }
  }
});

test("a third number before a heading or note cannot compete with numbers after it", () => {
  // Azure and MinerU put their numbers after Margin. OCR reads "3 . Margin".
  // The comparison drops the dot, so none of the checks on Old is a printed marker.
  for (const [previous, at] of [
    [{ kind: "heading", text: "Old Margin" }, 0],
    [{ kind: "paragraph", text: "Here.", notes: ["Old Margin"] }, 1],
  ]) {
    for (const source of ["conflict", "restored", "original"]) {
      const item = { kind: "list_item", text: "198 requests." };
      if (source !== "conflict") item.marker = "1.";
      if (source === "restored") item.marker_source = ["azure", "mineru"];
      const units = [previous, item];
      const chip = { ...registerFlag, id: "chip", kind: "marker_conflict", tokens: [0, 0],
        primary: item.text, checks: { azure: "1.", mineru: "2." } };
      for (const ocr of ["3", "3.\uFEFF", "３", "٣", "New 3", "( iii )"]) {
        const reading = { ...registerFlag, primary: "Old", tokens: [at, at + 1],
          checks: { azure: "", mineru: "", ocr } };
        const flags = source === "conflict" ? [chip, reading] : [reading];
        const page = flaggedPage(flags, units);
        const blocked = state => assert.ok(readingTransaction(state, "ref", ocr, "ocr") === null, ocr);
        blocked(page.state);
        blocked(flaggedPage(flags, units, f => f === reading).state);
        if (source === "conflict") {
          page.accept("chip", "2.", "mineru");
          blocked(page.state);
          page.command(commands.undo);
          blocked(page.state);
          page.command(commands.redo);
          blocked(page.state);
        }
        assert.deepEqual(fromDoc(page.state.doc), [previous, source === "conflict" ? { ...item, marker: "2." } : item]);
        assert.deepEqual(page.resolve(["ref"], { decision: "keep" }), [{ id: "ref", resolution: { decision: "keep" } }]);
      }
    }
  }
});

test("a separate numeric gap needs comparison only when there is a list number to compete with", () => {
  const heading = { kind: "heading", text: "Margin" };
  const gap = { ...registerFlag, kind: "missing_from_primary", tokens: [0, 0], primary: "", checks: { ocr: "3" } };
  const item = { kind: "list_item", text: "198 requests.", marker: "1.", marker_source: ["azure"] };
  const page = flaggedPage([gap], [heading, item]);
  assert.ok(readingTransaction(page.state, "ref", "3", "ocr") === null);
  const plain = flaggedPage([gap], [heading, { kind: "paragraph", text: item.text }]);
  plain.accept("ref", "3", "ocr");
  assert.equal(plain.words(), "3 Margin");
});

test("a moved number remains reserved for its own item even with its low flag hidden or resolved", () => {
  // Azure reads "1. Margin 198 requests. 2. 199 requests." and MinerU
  // reads "Margin 2. … 198 requests. 199 requests." Only one 2. exists.
  for (const restored of [false, true]) {
    const first = { kind: "list_item", text: "198 requests.", marker: "1." };
    if (restored) first.marker_source = ["azure"];
    const units = [{ kind: "heading", text: "Margin" }, first, { ...first, text: "199 requests.", marker: "2." }];
    const moved = { ...registerFlag, id: "move", kind: "moved", severity: "low",
      tokens: [4, 5], primary: "2.", checks: { mineru: "" } };
    for (const mineru of ["2.", "２.", "٢."]) {
      const change = { ...registerFlag, tokens: [1, 2], primary: "1.", checks: { azure: "", mineru } };
      for (const visible of [() => true, f => f === change]) {
        const page = flaggedPage([change, moved], units, visible);
        const blocked = () => assert.ok(readingTransaction(page.state, "ref", mineru, "mineru") === null, mineru);
        blocked();
        page.resolve(["move"], { decision: "keep" });
        blocked();
        page.command(commands.undo);
        blocked();
        assert.deepEqual(fromDoc(page.state.doc), units);
      }
    }
  }
});

test("a proposed number must still be free when a second choice is applied", () => {
  const units = [{ kind: "list_item", marker: "1.", text: "First" },
    { kind: "list_item", marker: "2.", text: "Second" }];
  const first = { ...registerFlag, tokens: [0, 1], primary: "1.", checks: { azure: "3." } };
  const second = { ...registerFlag, id: "second", tokens: [2, 3], primary: "2.", checks: { mineru: "3." } };
  const page = flaggedPage([first, second], units);
  const available = () => Boolean(readingTransaction(page.state, "second", "3.", "mineru"));
  assert.ok(available());
  page.accept("ref", "3.", "azure");
  assert.equal(available(), false);
  page.command(commands.undo);
  assert.ok(available());
  page.command(commands.redo);
  assert.equal(available(), false);
  assert.deepEqual(fromDoc(page.state.doc), [{ ...units[0], marker: "3." }, units[1]]);
});

test("a conflict can supply a new number but cannot repeat a number on another item", () => {
  const units = [{ kind: "list_item", text: "First" },
    { kind: "list_item", marker: "2.", text: "Second" }];
  const conflict = { ...registerFlag, kind: "marker_conflict", tokens: [0, 0], primary: "First",
    checks: { azure: "1.", mineru: "2." } };
  const page = flaggedPage([conflict], units);
  assert.ok(readingTransaction(page.state, "ref", "2.", "mineru") === null);
  page.accept("ref", "1.", "azure");
  assert.deepEqual(fromDoc(page.state.doc), [{ ...units[0], marker: "1." }, units[1]]);
});

test("a hidden move from a number in plain text also rules out using it as a chip", () => {
  const units = [{ kind: "list_item", marker: "1.", text: "First" }, { kind: "paragraph", text: "2. Second" }];
  const moved = { ...registerFlag, id: "move", kind: "moved", severity: "low",
    tokens: [2, 3], primary: "2.", checks: { mineru: "" } };
  const change = { ...registerFlag, tokens: [0, 1], primary: "1.", checks: { azure: "3.", mineru: "2." } };
  const page = flaggedPage([change, moved], units, f => f !== moved);
  assert.ok(readingTransaction(page.state, "ref", "2.", "mineru") === null);
  page.accept("ref", "3.", "azure");
  assert.deepEqual(fromDoc(page.state.doc), [{ ...units[0], marker: "3." }, units[1]]);
});

test("a number supplied by hand after opening the card protects a heading until undo", () => {
  const units = [{ kind: "heading", text: "Old Margin" }, { kind: "list_item", text: "198 requests." }];
  const flag = { ...registerFlag, tokens: [0, 1], primary: "Old", checks: { ocr: "3" } };
  const page = flaggedPage([flag], units);
  assert.ok(readingTransaction(page.state, "ref", "3", "ocr"));
  const at = inWords(page.state.doc, 1);
  const state = page.state.apply(page.state.tr.insert(at, N.marker.create({ value: "2." })));
  assert.ok(readingTransaction(state, "ref", "3", "ocr") === null);
  assert.ok(commands.undo(state, tr => assert.ok(readingTransaction(state.apply(tr), "ref", "3", "ocr"))));
});

test("damaged letter and Roman markers cannot become heading or note text", () => {
  for (const [previous, at] of [
    [{ kind: "heading", text: "Old Margin" }, 0],
    [{ kind: "paragraph", text: "Here.", notes: ["Old Margin"] }, 1],
  ]) {
    const units = [previous, { kind: "list_item", text: "198 requests." }];
    for (const [azure, mineru, ocr] of [
      ["(a)", "(b)", "c)"], ["(i)", "(ii)", "iii)"], ["(a)", "(b)", "(c"], ["(i)", "(ii)", "iii"], ["(a)", "(b)", "c"],
      ["(i)", "(ii)", "ⅲ）"], ["(a)", "(b)", "New c )"], ["(a)", "(b)", "c)\uFEFF"],
      // Dot leaders, bullets and dashes attached to the number do not hide it.
      ["(a)", "(b)", "\u2026c)"], ["(a)", "(b)", "...c)"], ["(i)", "(ii)", "...iii)"], ["(i)", "(ii)", "\u2026iii"],
      ["(a)", "(b)", "\u2022c)"], ["(a)", "(b)", "\u2014c)"], ["(a)", "(b)", "New\u2026c)"], ["(a)", "(b)", "(\u2026c)"], ["(a)", "(b)", "a-b)"], ["(i)", "(ii)", "i-ii)"], ["(a)", "(b)", "\u20a6)"],
    ]) {
      const conflict = { ...registerFlag, id: "chip", kind: "marker_conflict", tokens: [0, 0],
        primary: units[1].text, checks: { azure, mineru } };
      const change = { ...registerFlag, tokens: [at, at + 1], primary: "Old", checks: { azure: "", mineru: "", ocr } };
      const page = flaggedPage([conflict, change], units);
      assert.ok(readingTransaction(page.state, "ref", ocr, "ocr") === null, ocr);
      page.accept("chip", mineru, "mineru");
      assert.ok(readingTransaction(page.state, "ref", ocr, "ocr") === null, ocr);
      assert.deepEqual(fromDoc(page.state.doc), [previous, { ...units[1], marker: mineru }]);
    }
  }
});

test("changing an amount's paragraph to a heading invalidates the numeric shortcut until undo", () => {
  const units = [{ kind: "paragraph", text: "10 Margin" }, { kind: "list_item", text: "198 requests." }];
  const chip = { ...registerFlag, id: "chip", kind: "marker_conflict", tokens: [0, 0],
    primary: units[1].text, checks: { azure: "1.", mineru: "2." } };
  const amount = { ...registerFlag, tokens: [0, 1], primary: "10", checks: { azure: "", mineru: "", ocr: "3" } };
  const page = flaggedPage([chip, amount], units);
  page.accept("chip", "2.", "mineru");
  const available = () => Boolean(readingTransaction(page.state, "ref", "3", "ocr"));
  assert.ok(available());
  page.command(commands.kind("heading"));
  assert.equal(fromDoc(page.state.doc)[0].kind, "heading");
  assert.equal(available(), false);
  page.command(commands.undo);
  assert.ok(available());
  page.command(commands.redo);
  assert.equal(available(), false);
});

test("a plain printed number is reserved even without a moved flag and after manual typing", () => {
  const first = { kind: "list_item", text: "198 requests.", marker: "1." };
  const second = { kind: "list_item", text: "199 requests." };
  const change = { ...registerFlag, tokens: [1, 2], primary: "1.", checks: { azure: "", mineru: "2." } };
  const missing = { ...registerFlag, id: "other", kind: "only_in_primary", tokens: [4, 5],
    primary: "2.", severity: "medium", checks: { mineru: "", ocr: "" } };
  const units = [{ kind: "heading", text: "Margin" }, first, second];
  const printed = [...units.slice(0, 2), { ...second, text: "2. 199 requests." }];
  for (const flags of [[change, missing], [change]]) {
    const page = flaggedPage(flags, printed);
    assert.ok(readingTransaction(page.state, "ref", "2.", "mineru") === null);
  }
  const page = flaggedPage([change], units);
  const available = () => Boolean(readingTransaction(page.state, "ref", "2.", "mineru"));
  assert.ok(available());
  page.type(inWords(page.state.doc, 2), "2. ");
  assert.deepEqual(fromDoc(page.state.doc), printed);
  assert.equal(available(), false);
  page.command(commands.undo);
  assert.ok(available());
  page.command(commands.redo);
  assert.equal(available(), false);
});

test("a compound marker has one identity across dash runs and separate printed words", () => {
  const first = { kind: "list_item", marker: "1.", text: "198 requests." };
  for (const marker of ["2.—(1)", "2. (1)", "２. (１)", "2.--(1)"]) {
    for (const second of [
      { kind: "list_item", marker, text: "199 requests." },
      { kind: "list_item", text: marker + " 199 requests." },
    ]) {
      for (const mineru of ["2.—(1)", "2.--(1)", "٢.–(١)"]) {
        const change = { ...registerFlag, tokens: [0, 1], primary: "1.", checks: { azure: "2.—(2)", mineru } };
        const page = flaggedPage([change], [first, second]);
        assert.ok(readingTransaction(page.state, "ref", mineru, "mineru") === null, marker + " " + mineru);
        assert.ok(readingTransaction(page.state, "ref", "2.—(2)", "azure"));
      }
    }
  }
});

test("OCR lookalikes of letter markers cannot become a heading or margin note", () => {
  for (const [previous, at] of [
    [{ kind: "heading", text: "Old Margin" }, 0],
    [{ kind: "paragraph", text: "Here.", notes: ["Old Margin"] }, 1],
  ]) {
    const units = [previous, { kind: "list_item", text: "198 requests." }];
    const chip = { ...registerFlag, id: "chip", kind: "marker_conflict", tokens: [0, 0],
      primary: units[1].text, checks: { azure: "(a)", mineru: "(b)" } };
    // Cyrillic es, Greek omicron and a Cyrillic letter inside a longer reading.
    for (const ocr of ["\u0441)", "(\u0441)", "\u03bf)", "New (\u0441 )", "\u0441\uFEFF）", "\u2026\u0441)", "...\u0441)", "\u0456)", "\u2026\u03b9)"]) {
      const change = { ...registerFlag, primary: "Old", tokens: [at, at + 1], checks: { azure: "", mineru: "", ocr } };
      const page = flaggedPage([chip, change], units);
      assert.ok(readingTransaction(page.state, "ref", ocr, "ocr") === null, ocr);
      page.accept("chip", "(b)", "mineru");
      assert.ok(readingTransaction(page.state, "ref", ocr, "ocr") === null, ocr);
      assert.deepEqual(fromDoc(page.state.doc), [previous, { ...units[1], marker: "(b)" }]);
    }
  }
});

test("a moved part of a compound number stays reserved when the movement is hidden or resolved", () => {
  const first = { kind: "list_item", marker: "1.", text: "198 requests." };
  const moved = { ...registerFlag, id: "move", kind: "moved", severity: "low", tokens: [4, 5],
    primary: "2.", checks: { mineru: "" } };
  for (const second of [
    { kind: "list_item", marker: "2. (1)", text: "199 requests." },
    { kind: "list_item", text: "2. (1) 199 requests." },
    { kind: "list_item", marker: "２.―(１)", text: "199 requests." },
    { kind: "list_item", marker: "2.—(1)", text: "199 requests." },
  ]) {
    const units = [{ kind: "heading", text: "Margin" }, first, second];
    for (const mineru of ["2.", "(1)", "٢."]) {
      const change = { ...registerFlag, tokens: [1, 2], primary: "1.", checks: { azure: "3.", mineru } };
      for (const visible of [() => true, f => f !== moved]) {
        const page = flaggedPage([change, moved], units, visible);
        const blocked = () => assert.ok(readingTransaction(page.state, "ref", mineru, "mineru") === null, mineru);
        blocked();
        page.resolve(["move"], { decision: "keep" });
        blocked();
        page.command(commands.undo);
        blocked();
        assert.ok(readingTransaction(page.state, "ref", "3.", "azure"));
        assert.deepEqual(fromDoc(page.state.doc), units);
      }
    }
  }
});

test("a marker and leading body number reserve their compound on both original and edited pages", () => {
  const first = { kind: "list_item", marker: "1.", text: "198 requests." };
  const second = { kind: "list_item", marker: "2.", text: "199 requests." };
  const change = { ...registerFlag, tokens: [0, 1], primary: "1.", checks: { azure: "2.—(2)", mineru: "2.—(1)" } };
  const available = page => Boolean(readingTransaction(page.state, "ref", "2.—(1)", "mineru"));
  for (const prefix of ["(1) ", "(١) ", "— (１) "]) {
    const printed = [first, { ...second, text: prefix + second.text }];
    const original = flaggedPage([change], printed);
    assert.equal(available(original), false);
    assert.ok(readingTransaction(original.state, "ref", "2.—(2)", "azure"));
    const page = flaggedPage([change], [first, second]);
    assert.equal(available(page), true);
    page.type(inWords(page.state.doc, 1), prefix);
    assert.deepEqual(fromDoc(page.state.doc), printed);
    assert.equal(available(page), false);
    page.command(commands.undo);
    assert.equal(available(page), true);
    page.command(commands.redo);
    assert.equal(available(page), false);
  }
});

test("equivalent OCR spelling cannot hide another item's printed number", () => {
  const first = { kind: "list_item", marker: "1.", text: "198 requests." };
  for (const [printed, mineru] of [
    ["2.―(1)", "2.—(1)"], ["2.(1)", "2.—(1)"], ["2. — (1)", "2.-(1)"],
    ["(\u0441)", "(c)"], ["(\u03bf)", "(o)"], ["(A)", "(a)"],
    // Every hyphen and dash, letter case after a digit, spaces or filler inside
    // brackets, and a body printed straight after the number.
    ["2.\u2011(1)", "2.\u2014(1)"], ["2.\u2010(1)", "2.\u2014(1)"], ["2.\u2212(1)", "2.\u2014(1)"],
    ["2a.", "2A."], ["(1a)", "(1A)"], ["2a.\u2014(1b)", "2A.\u2014(1B)"], ["2. ( 1 )", "2.\u2014(1)"], ["2 . (1)", "2.\u2014(1)"], ["2. _ (1)", "2.\u2014(1)"],
  ]) {
    const change = { ...registerFlag, primary: "1.", tokens: [0, 1], checks: { azure: "3.", mineru } };
    const other = { kind: "list_item", text: printed + " 199 requests." };
    const page = flaggedPage([change], [first, other]);
    assert.ok(readingTransaction(page.state, "ref", mineru, "mineru") === null, printed);
    page.accept("ref", "3.", "azure");
    assert.deepEqual(fromDoc(page.state.doc), [{ ...first, marker: "3." }, other]);
  }
});

test("a number printed straight against its body is still that item's number", () => {
  const first = { kind: "list_item", marker: "1.", text: "198 requests." };
  for (const [marker, text, reading] of [
    ["2.", "(1)199 requests.", "2.\u2014(1)"], [null, "2. (1)199 requests.", "2.\u2014(1)"], [null, "2.(1)Requests.", "2.\u2014(1)"],
    [null, "2.Requests.", "2."], [null, "(b)Requests.", "(b)"], [null, "2a.Requests.", "2A."], [null, "(1)\u2014Requests.", "(1)"],
  ]) {
    const other = { kind: "list_item", text, ...(marker ? { marker } : {}) };
    const change = { ...registerFlag, tokens: [0, 1], primary: "1.", checks: { azure: "3.", mineru: reading } };
    const page = flaggedPage([change], [first, other]);
    assert.ok(readingTransaction(page.state, "ref", reading, "mineru") === null, text);
    page.accept("ref", "3.", "azure");
    assert.deepEqual(fromDoc(page.state.doc), [{ ...first, marker: "3." }, other]);
  }
});

test("a reference in running text does not reserve the number it cites", () => {
  const first = { kind: "list_item", marker: "1.", text: "Requests." };
  for (const text of ["As in subsection (2), requests.", "Under section 3(2)(a) requests.", "Paid N2.50 for co-op."]) {
    const change = { ...registerFlag, tokens: [0, 1], primary: "1.", checks: { azure: "(2)" } };
    const page = flaggedPage([change], [first, { kind: "paragraph", text }]);
    assert.ok(readingTransaction(page.state, "ref", "(2)", "azure"), text);
  }
});

test("ordinary words after an apostrophe, hyphen or slash are not taken for numbers", () => {
  const units = [{ kind: "heading", text: "Old Margin" }, { kind: "list_item", marker: "1.", text: "Requests." }];
  for (const words of ["Minister's.", "co-op.", "and/or.", "Ministers\u2026"]) {
    const change = { ...registerFlag, tokens: [0, 1], primary: "Old", checks: { azure: words } };
    const page = flaggedPage([change], units);
    assert.ok(readingTransaction(page.state, "ref", words, "azure"), words);
  }
});

test("the target itself does not block a spelling correction but another owner still does", () => {
  for (const [marker, azure] of [["2.", "٢."], ["2.—(1)", "2.-(1)"], ["2.—(1)", "2.--(1)"], ["2a.", "2A."]]) {
    const first = { kind: "list_item", marker, text: "198 requests." };
    const change = { ...registerFlag, tokens: [0, 1], primary: marker, checks: { azure } };
    const page = flaggedPage([change], [first]);
    assert.ok(readingTransaction(page.state, "ref", azure, "azure"));
    page.accept("ref", azure, "azure");
    assert.deepEqual(fromDoc(page.state.doc), [{ ...first, marker: azure }]);
    page.command(commands.undo);
    assert.deepEqual(fromDoc(page.state.doc), [first]);
    const repeated = flaggedPage([change], [first, { ...first, text: "199 requests." }]);
    assert.ok(readingTransaction(repeated.state, "ref", azure, "azure") === null);
  }
});

test("restored numbers do not block independent corrections to wording or amounts", () => {
  const units = [{ kind: "heading", text: "Old Margin" },
    { kind: "list_item", text: "198 requests.", marker: "1.", marker_source: ["azure"] }];
  const heading = { ...registerFlag, id: "heading", tokens: [0, 1], primary: "Old", checks: { azure: "New" } };
  const amount = { ...registerFlag, tokens: [3, 4], checks: { mineru: "199" } };
  const page = flaggedPage([heading, amount], units);
  page.accept("heading", "New", "azure");
  page.accept("ref", "199", "mineru");
  assert.deepEqual(fromDoc(page.state.doc), [{ ...units[0], text: "New Margin" }, { ...units[1], text: "199 requests." }]);
});

test("when checks mix a number with prose only their independently confirmed wording can be used", () => {
  const units = [{ kind: "heading", text: "Old Margin" }, { kind: "list_item", text: "198 requests." }];
  const conflict = { ...registerFlag, id: "chip", kind: "marker_conflict", tokens: [0, 0],
    primary: units[1].text, checks: { azure: "1.", mineru: "2." } };
  for (const ocr of ["New 3", "New 3.\uFEFF", "New ( iii )", "New", ""]) {
    const heading = { ...registerFlag, tokens: [0, 1], primary: "Old",
      checks: { azure: "New 1.", mineru: "New 2.", ocr } };
    const page = flaggedPage([heading, conflict], units);
    page.accept("chip", "2.", "mineru");
    assert.equal(Boolean(readingTransaction(page.state, "ref", ocr, "ocr")), ocr === "New");
    assert.ok(readingTransaction(page.state, "ref", "New 1.", "azure") === null);
  }
});

test("a conflicting number and a missing word at the same position cannot insert a number twice", () => {
  const units = [{ kind: "list_item", text: "198 requests." }];
  const conflict = { ...registerFlag, kind: "marker_conflict", id: "chip", tokens: [0, 0],
    primary: units[0].text, checks: { azure: "1.", mineru: "2." } };
  const gap = { ...conflict, id: "gap", kind: "missing_from_primary", primary: "" };
  const page = flaggedPage([gap, conflict], units);
  assert.ok(readingTransaction(page.state, "gap", "1.", "azure") === null);
  page.accept("chip", "1.", "azure");
  assert.ok(readingTransaction(page.state, "gap", "2.", "mineru") === null);
  assert.deepEqual(fromDoc(page.state.doc), [{ ...units[0], marker: "1." }]);
  page.command(commands.undo);
  assert.deepEqual(fromDoc(page.state.doc), units);
  page.type(inWords(page.state.doc, 0), "2. ");
  assert.ok(readingTransaction(page.state, "chip", "1.", "azure") === null);
  const hidden = flaggedPage([gap, conflict], units, f => f === gap);
  assert.ok(readingTransaction(hidden.state, "gap", "1.", "azure") === null);
  const body = { ...registerFlag, tokens: [0, 1], checks: { mineru: "2. 199" } };
  const mixed = flaggedPage([conflict, body], units);
  assert.ok(readingTransaction(mixed.state, "ref", "2. 199", "mineru") === null);
  assert.ok(readingTransaction(mixed.state, "chip", "2.", "mineru"));
});

test("a check cannot put the next list item's number in the preceding paragraph", () => {
  // Both checks read "Section ends hen." and then supply different list numbers.
  const units = [{ kind: "paragraph", text: "Section ends here." }, { kind: "list_item", text: "198 requests." }];
  const conflict = { ...registerFlag, kind: "marker_conflict", id: "chip", tokens: [0, 0],
    primary: units[1].text, checks: { azure: "1.", mineru: "2." } };
  const previous = { ...registerFlag, tokens: [2, 3], primary: "here.", checks: { azure: "hen. 1.", mineru: "hen. 2." } };
  const distant = { ...registerFlag, id: "first", tokens: [0, 1], primary: "Section", checks: { azure: "Item" } };
  const page = flaggedPage([previous, distant, conflict], units);
  assert.ok(readingTransaction(page.state, "ref", "hen. 1.", "azure") === null);
  page.accept("chip", "2.", "mineru");
  assert.ok(readingTransaction(page.state, "ref", "hen. 1.", "azure") === null);
  assert.ok(readingTransaction(page.state, "first", "Item", "azure"));
  assert.deepEqual(fromDoc(page.state.doc), [units[0], { ...units[1], marker: "2." }]);
  const hidden = flaggedPage([previous, conflict], units, f => f !== conflict);
  assert.ok(readingTransaction(hidden.state, "ref", "hen. 2.", "mineru") === null);
});

test("dot leaders on either side of a unit boundary cannot hide a number conflict", () => {
  const units = [{ kind: "paragraph", text: "Ends here. ‥" }, { kind: "list_item", text: "… 198 requests." }];
  const conflict = { ...registerFlag, kind: "marker_conflict", id: "chip", tokens: [0, 0],
    primary: units[1].text, checks: { azure: "1.", mineru: "2." } };
  const gap = { ...conflict, id: "gap", kind: "missing_from_primary", tokens: [4, 4], primary: "" };
  const previous = { ...registerFlag, tokens: [1, 2], primary: "here.", checks: { azure: "hen. 1." } };
  const page = flaggedPage([conflict, gap, previous], units);
  assert.ok(readingTransaction(page.state, "gap", "1.", "azure") === null);
  assert.ok(readingTransaction(page.state, "ref", "hen. 1.", "azure") === null);
  assert.ok(readingTransaction(page.state, "chip", "1.", "azure"));
});

test("split readings use the comparison's whitespace even around dot leaders", () => {
  const chip = { ...registerFlag, id: "chip", primary: "1.", tokens: [0, 1], checks: { azure: "199", mineru: "2." } };
  const body = { ...registerFlag, tokens: [2, 3], checks: { azure: "", mineru: "199" } };
  for (const separator of ["\u0085", "\u001c", "\u001d", "\u001e", "\u001f", "\u00a0", "\u2028", "\u3000"]) {
    for (const space of [separator, separator + " "]) {
      const units = [{ kind: "paragraph", marker: "1.", text: "…" + space + "198 requests." }];
      const number = flaggedPage([chip, { ...body, checks: { azure: "" } }], units);
      assert.ok(readingTransaction(number.state, "chip", "199", "azure") === null);
      assert.ok(readingTransaction(number.state, "chip", "2.", "mineru"));
      const page = flaggedPage([{ ...chip, checks: { azure: "199" } }, body], units);
      assert.ok(readingTransaction(page.state, "ref", "", "azure") === null);
      page.accept("ref", "199", "mineru");
      assert.equal(page.words(), "…" + space + "199 requests.");
    }
  }
});

test("a byte order mark within the text is not a comparison word break", () => {
  const units = [{ kind: "paragraph", text: "Section 198 requests." }];
  for (const [offset, extra] of [[8, "0\ufeff"], [11, "\ufeff0"]]) {
    const page = flaggedPage([{ ...registerFlag, tokens: [1, 2] }], units);
    page.type(inWords(page.state.doc, 0, offset), extra);
    assert.ok(readingTransaction(page.state, "ref", "199", "azure") === null);
    assert.ok(readingTransaction(page.state, "ref", "", "azure") === null);
  }
});

test("a disputed list number cannot also be inserted before a short heading or margin note", () => {
  // restore_markers accepts a missing number before this item's heading or
  // the previous item's notes. The text comparison reports a separate gap.
  for (const [previous, at] of [
    [{ kind: "heading", text: "Margin" }, 0],
    [{ kind: "paragraph", text: "Section ends here.", notes: ["Margin"] }, 3],
    [{ kind: "paragraph", text: "Ends here.", notes: ["See", "Margin"] }, 2],
  ]) {
    const units = [previous, { kind: "list_item", text: "198 requests." }];
    const conflict = { ...registerFlag, id: "chip", kind: "marker_conflict", tokens: [0, 0],
      primary: units[1].text, checks: { azure: "1.", mineru: "2." } };
    const gap = { ...conflict, id: "gap", kind: "missing_from_primary", tokens: [at, at], primary: "" };
    const page = flaggedPage([gap, conflict], units);
    assert.ok(readingTransaction(page.state, "gap", "1.", "azure") === null);
    page.accept("chip", "2.", "mineru");
    assert.ok(readingTransaction(page.state, "gap", "1.", "azure") === null);
    assert.deepEqual(fromDoc(page.state.doc), [previous, { ...units[1], marker: "2." }]);
    page.command(commands.undo);
    assert.ok(readingTransaction(page.state, "gap", "2.", "mineru") === null);
    page.command(commands.redo);
    assert.ok(readingTransaction(page.state, "gap", "2.", "mineru") === null);
    const hidden = flaggedPage([gap, conflict], units, f => f === gap);
    assert.ok(readingTransaction(hidden.state, "gap", "1.", "azure") === null);
  }
});

test("a displaced number in a longer reading cannot replace text, but an independent wording can", () => {
  const units = [{ kind: "heading", text: "Old Margin" }, { kind: "list_item", text: "198 requests." }];
  const conflict = { ...registerFlag, id: "chip", kind: "marker_conflict", tokens: [0, 0],
    primary: units[1].text, checks: { azure: "1.", mineru: "2. (a)" } };
  for (const words of ["New 1.", "1. New", "New 2. (a)", "(a) New", "New １."]) {
    const heading = { ...registerFlag, tokens: [0, 1], primary: "Old", checks: { azure: words, mineru: "New" } };
    const page = flaggedPage([conflict, heading], units);
    assert.ok(readingTransaction(page.state, "ref", words, "azure") === null);
    page.accept("ref", "New", "mineru");
    assert.equal(page.words(), "New Margin");
  }
});

test("a number chip dropped inside the selected words cannot be replaced or deleted as text", () => {
  const units = [{ kind: "paragraph", marker: "1.", text: "198 requests." }];
  const page = flaggedPage([{ ...registerFlag, tokens: [1, 2] }], units);
  const pos = inWords(page.state.doc, 0) - 1;
  const chip = NodeSelection.create(page.state.doc, pos);
  const moved = page.state.apply(page.state.tr.delete(pos, pos + 1).insert(pos + 1, chip.node));
  assert.equal(moved.doc.nodeAt(pos + 1).type, N.marker);
  assert.ok(readingTransaction(moved, "ref", "199", "azure") === null);
  assert.ok(readingTransaction(moved, "ref", "", "azure") === null);
});

test("a missing word at the end stays separate and cannot be inserted into a stale gap", () => {
  const units = [{ kind: "paragraph", text: "Section 198" }];
  const gap = { ...registerFlag, kind: "missing_from_primary", primary: "", tokens: [2, 2] };
  const page = flaggedPage([gap], units);
  page.accept("ref", "199", "azure");
  assert.equal(page.words(), "Section 198 199");
  page.command(commands.undo);
  assert.equal(page.words(), "Section 198");
  page.type(inWords(page.state.doc, 0, page.words().length), "0");
  assert.ok(readingTransaction(page.state, "ref", "199", "azure") === null);
  const inside = flaggedPage([{ ...gap, tokens: [1, 1] }], units);
  inside.accept("ref", "199", "azure");
  assert.equal(inside.words(), "Section 199 198");
});

test("a mapped highlight must still cover whole words at both edges", () => {
  for (const offset of [0, 3]) {
    const page = flaggedPage([registerFlag]);
    page.type(inWords(page.state.doc, 0, registerText.indexOf("198") + offset), "0");
    assert.deepEqual(page.highlights(), ["198"]);
    assert.ok(readingTransaction(page.state, "ref", "199", "azure") === null);
    assert.ok(readingTransaction(page.state, "ref", "", "azure") === null);
    page.command(commands.undo);
    page.accept("ref", "199", "azure");
    assert.equal(page.words(), registerText.replace("198", "199"));
  }
});

test("a separate word beside a highlight does not block a valid replacement", () => {
  const page = flaggedPage([registerFlag]);
  page.type(inWords(page.state.doc, 0, registerText.indexOf("198")), "number ");
  page.accept("ref", "199", "azure");
  assert.equal(page.words(), registerText.replace("198", "number 199"));
});

test("a flag past a final margin note's last word stays inside the document", () => {
  const units = [{ kind: "paragraph", text: "The levy is due.", notes: ["Levy"] }];
  const state = stateOf(units);
  const flag = { id: "f1", severity: "medium", kind: "missing_from_primary", tokens: [99, 99] };
  const found = initialDecorations(state.doc, [flag], units, units).find();
  assert.ok(found.length >= 1);
  for (const decoration of found) assert.ok(decoration.from <= state.doc.content.size);
});

test("table commands on a selection from a paragraph into a table do nothing rather than throw", () => {
  let state = stateOf([PAGE[4], TAX_TABLE]);
  const into = inBlock(state.doc, N.table_cell, 4, 1);
  state = state.apply(state.tr.setSelection(TextSelection.create(state.doc, inWords(state.doc, 0, 2), into)));
  for (const name of ["addRowAfter", "addRowBefore", "toggleHeaderRow"]) {
    assert.doesNotThrow(() => apply(state, commands[name]), name);
  }
});

test("a correction preserves the moved margin note on save, reopen and preview conversion", () => {
  const units = [
    { kind: "paragraph", text: "Opening words." },
    { kind: "paragraph", text: "The rules apply." },
  ];
  let state = stateOf(units);
  state = select(state, inWords(state.doc, 0));
  state = press(state, "Mod-Alt-n");
  state = state.apply(state.tr.insertText("Application."));
  state = press(state, "Alt-Shift-ArrowDown");
  state = press(state, "Alt-Shift-ArrowUp");
  assert.deepEqual(fromDoc(state.doc)[0].notes, ["Application."]);
  state = press(state, "Alt-Shift-ArrowDown");
  state = select(state, inWords(state.doc, 1, 4), inWords(state.doc, 1, 9));
  state = state.apply(state.tr.insertText("regulations"));
  const saved = JSON.parse(JSON.stringify(fromDoc(state.doc)));
  const reopened = stateOf(saved);
  assert.deepEqual(fromDoc(reopened.doc), [
    units[0], { kind: "paragraph", text: "The regulations apply.", notes: ["Application."] },
  ]);
});

// --- a list read as one paragraph, and the reader's words about a picture ------------------------------

const HINTS = JSON.parse(readFileSync(new URL("../../../tests/fixtures/page_hints.json", import.meta.url), "utf8"));

test("the page's rules answer the examples the server's rules are held to", () => {
  for (const [line, wanted] of HINTS.joined) {
    const starts = joinedItems(line);
    assert.equal(starts.length, wanted.length, line);
    wanted.forEach((words, i) => assert.ok(line.slice(starts[i]).startsWith(words), line));
  }
  for (const [words, wanted] of HINTS.picture) assert.equal(describesPicture(words), wanted, words);
});

const JOINED = { kind: "list_item", marker: "1.", text: "Establishment of the Board. 2. Objects of the Board. 3. Head office.", notes: ["Contents."] };

test("a joined list is split into a line for each item, in one step to undo", () => {
  let state = stateOf([{ kind: "paragraph", text: "SECTION :" }, JOINED, { kind: "paragraph", text: "After." }]);
  state = select(state, inWords(state.doc, 1, 3));
  const split = apply(state, commands.splitItems);
  assert.ok(split.done);
  assert.deepEqual(fromDoc(split.state.doc), [
    { kind: "paragraph", text: "SECTION :" },
    { kind: "list_item", marker: "1.", text: "Establishment of the Board.", notes: ["Contents."] },
    { kind: "list_item", text: "2. Objects of the Board." },
    { kind: "list_item", text: "3. Head office." },
    { kind: "paragraph", text: "After." },
  ]);
  assert.equal(pageHints(split.state.doc).lists, 0);
  assert.deepEqual(fromDoc(apply(split.state, commands.undo).state.doc), fromDoc(state.doc));
});

test("lists inside an item are split with it, and formatting stays on its words", () => {
  const text = "4.—(1) The Board shall— (a) meet ; and (b) report. (2) It may act.";
  const at = text.indexOf("report");
  const state = stateOf([{ kind: "paragraph", text, level: 1, marks: [{ type: "bold", start: at, end: at + 6 }] }]);
  const units = fromDoc(apply(state, commands.splitAllItems).state.doc);
  assert.deepEqual(units.map((u) => u.text), ["4.—(1) The Board shall—", "(a) meet ; and", "(b) report.", "(2) It may act."]);
  assert.deepEqual(units[2].marks, [{ type: "bold", start: 4, end: 10 }]);
  assert.deepEqual(units.map((u) => u.level), [1, undefined, undefined, 1]);
});

test("the split is offered only where a list is joined, and only for the unit in hand", () => {
  let state = stateOf([{ kind: "paragraph", text: "Paragraphs (a), (b) and (c) apply." }, JOINED, { kind: "heading", text: JOINED.text }]);
  assert.equal(apply(state, commands.splitItems).done, false);
  assert.equal(pageHints(state.doc).lists, 1);
});

test("a picture's description is found and can be taken off the page, which keeps a unit", () => {
  const words = "Pure white background with no visible text";
  let state = stateOf([{ kind: "paragraph", text: "Kept." }, { kind: "paragraph", text: words }]);
  assert.deepEqual(pageHints(state.doc).pictures, [{ index: 1, words }]);
  assert.deepEqual(fromDoc(apply(state, commands.removeUnit(1)).state.doc), [{ kind: "paragraph", text: "Kept." }]);
  state = stateOf([{ kind: "paragraph", text: words }]);
  assert.deepEqual(fromDoc(apply(state, commands.removeUnit(0)).state.doc), [{ kind: "paragraph", text: "" }]);
});
