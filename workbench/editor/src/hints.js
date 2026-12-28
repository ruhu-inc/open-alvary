// The two faults of a machine reading a reviewer settles on the page: a printed list read as one paragraph,
// and the reader's own words about a picture. The same rules as workbench/page_hints.py, which finds them
// for a whole document; both are held to tests/fixtures/page_hints.json.

const RUN = 3; // a run of plain numbers this long is a list; two may be a sentence that names a number
// What stands before an item of a lettered or bracketed list: the end of the item above it.
const ENDS = /[;:.—–]["”’»]?\s*(?:(?:and|or|et|ou|na|cyangwa)\s+)?$/;
// "section 2. The" names a provision; "51. Regulations 52. Interpretation" starts one.
const NAMES = /(?:(?<!this )(?<![\p{L}\p{N}_])(?:section|article|rule|regulation|paragraph|item|part|chapter)|(?<![\p{L}\p{N}_])(?:art|arts|nos?|para|sec|s)\.?|\d\s*(?:and|or|to|et|ou))\s*$/iu;
const CAPITAL = /^["“‘«(]?\p{Lu}/u;

function numbers(text) {
  const first = /^\s*(\d{1,3})\.(?!\d)/.exec(text);
  if (!first) return [];
  const found = [];
  let wanted = Number(first[1]) + 1, at = first[0].length;
  for (;;) {
    let next = null;
    for (const item of text.slice(at).matchAll(new RegExp(`(?<=\\s)${wanted}\\.\\s*`, "g"))) {
      const start = at + item.index;
      if (CAPITAL.test(text.slice(start + item[0].length)) && !NAMES.test(text.slice(0, start))) { next = item; break; }
    }
    if (!next) return found.length + 1 >= RUN ? found : [];
    found.push(at + next.index);
    at += next.index + next[0].length;
    wanted++;
  }
}

function bracketed(text, labels) {
  const found = [];
  let at = 0, last = 0;
  for (const [index, label] of labels.entries()) {
    let next = null;
    for (const item of text.slice(at).matchAll(new RegExp(`(?<![\\p{L}\\p{N}_])\\(${label}\\)`, "gu"))) {
      const before = text.slice(0, at + item.index);
      if ((index === 0 && !before.trim()) || ENDS.test(before)) { next = item; break; }
    }
    if (!next) break;
    const before = text.slice(0, at + next.index);
    // The first item only where words lead up to it: not in "4.—(1) The capital", whose number opens the line.
    if (index || (/\p{L}{2}/u.test(before) && /\s$/.test(before))) found.push(at + next.index);
    at += next.index + next[0].length;
    last = index;
  }
  return last ? found : [];
}

const DIGITS = Array.from({ length: 99 }, (_, i) => String(i + 1));
const LETTERS = [..."abcdefghijklmnopqrstuvwxyz"];

// Where a new line belongs in a list read as one paragraph; none for any other text.
export function joinedItems(text) {
  for (const found of [() => numbers(text), () => bracketed(text, DIGITS), () => bracketed(text, LETTERS)]) {
    const starts = found();
    if (starts.length) return starts;
  }
  return [];
}

// Every place to split, lists inside an item included: [{ at, outer }] in order.
export function itemStarts(text, base = 0, outer = true) {
  const starts = joinedItems(text);
  if (!starts.length) return [];
  const edges = [0, ...starts, text.length];
  return edges.slice(0, -1).flatMap((from, i) => [
    ...(i ? [{ at: base + from, outer }] : []),
    ...itemStarts(text.slice(from, edges[i + 1]), base + from, false),
  ]);
}

const PICTURE = [
  /\bno (?:visible|discernible|readable|legible) (?:text|words|symbols|objects|content|features)\b/i,
  /\bdiscernible (?:text|symbols|objects|features)\b/i,
  /^(?:a |an |the )?(?:pure |solid |plain |completely |entirely )*(?:white|black|blank|gr[ae]y) (?:background|image)(?: with\b|[^\p{L}\p{N}_]*$)/iu,
  /^(?:the|this|an?) (?:image|picture|photograph|photo) (?:shows|depicts|contains|displays|features)\b/i,
];

export function describesPicture(text) {
  return text.length <= 600 && PICTURE.some((rule) => rule.test(text.trim()));
}
