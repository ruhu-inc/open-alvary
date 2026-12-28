// A published text laid out from its structure, with no DOM and no imports, so the same file runs
// in the browser and under `node --test` (tests/test_published_text.mjs).
//
// The website's data path serves one text's words (`canonical_text`) and its nodes as `reader-1`
// (docs: PRD-04): UTF-8 byte spans over those words (`start_byte`, `end_byte`) with a kind. A full
// node also has an `id`, a `locator`, the printed number (`label`) and the heading; an indentation
// node (a subsection, paragraph or subparagraph) has its `locator` and how far its words are set in
// (`depth`).
// Nodes come in document order and carry no parent: a node is inside another when its span is,
// which the server confirms agrees with the corpus before it sends them.
//
// The words are cut where the text itself breaks them (a blank line between two blocks, as
// oa-text-1 writes them), and where an article or a section opens inside a block, as one does that a
// reviewer found in a paragraph the reading ran together: it needs a place of its own for a link to
// open. No other node cuts a block ("23. (1) …" holds section 23 and its subsection 1). Each block is then a heading, a paragraph
// or a table, from the nodes that open in it. The pieces, joined in order, are the text: every
// character once.

export type TextNode = {
  kind: string;
  start_byte: number;
  end_byte: number;
  id?: string;
  locator?: string;
  label?: string | null;
  heading?: string | null;
  cell_states?: Record<string, string> | null;
  depth?: number;
};

export type TextVersion = {
  id: string;
  language?: string | null;
  canonical_text: string;
  content_hash: string;
  bytes: number; // the text's length in UTF-8, as the data path states it
  component_role?: "main" | "annex" | "opinion" | null;
  component_key?: string | null;
  component_order?: number | null;
  component_title?: string | null;
  component_pages?: string | null;
  component_status_override?: string | null;
  component_status_note?: string | null;
  document_id?: string | null;
};

// `inner`: the ids of the other parts that open in the piece ("23. (1) …" holds section 23, whose id it
// has, and subsection 1): a link to one opens the piece it is in.
export type Piece =
  // The line feeds between two blocks, and the one that ends the text.
  | { type: "gap"; text: string }
  | {
      type: "heading";
      text: string;
      id: string | null;
      inner: string[];
      kind: string; // the kind of the node it heads
      level: number; // the HTML heading level, 3 to 6
      rank: 1 | 2 | 3 | 4; // 1 the document's title, 2 a part or chapter, 3 a division, 4 an article or section
      printed: boolean; // inside the document's own printed table of contents
    }
  | {
      type: "paragraph";
      text: string;
      id: string | null;
      inner: string[];
      depth: number; // 0 a section's or article's own words … 3 a sub-paragraph
      lead: number; // how many characters at the start are the provision's printed number
      printed: boolean;
    }
  | {
      type: "table";
      text: string;
      id: string | null;
      inner: string[];
      rows: string[][];
      states: Record<string, string>;
      printed: boolean;
    };

export type Entry = {
  id: string;
  label: string;
  part: boolean; // a title, part, chapter, division, schedule or annex, not a provision
};

export type Laid = { pieces: Piece[]; contents: Entry[] };

// What the Contents lists, and what a reader links to.
const PROVISIONS = new Set(["article", "section"]);
const PARTS = new Set([
  "title",
  "part",
  "chapter",
  "division",
  "schedule",
  "annex",
]);
// The document's own printed table of contents: shown where it is printed, never listed again.
const PRINTED_CONTENTS = new Set(["contents", "contents_entry"]);
// The kinds whose block can be their heading. A closed list: a kind the page does not know is a
// container, never a heading and never listed.
const HEADED = new Set([
  "document",
  "preamble",
  "notice",
  "contents",
  "title",
  "part",
  "chapter",
  "division",
  "schedule",
  "annex",
  "article",
  "section",
  "opinion",
  "order",
]);
// A Contents entry longer than this is cut at a word.
const ENTRY_LIMIT = 140;
const RANKS: Record<string, 1 | 2 | 3 | 4> = {
  document: 1,
  title: 2,
  part: 2,
  chapter: 2,
  schedule: 2,
  annex: 2,
  article: 4,
  section: 4,
};
// Locator tokens (sec_23__subsec_1, chap_ii__dvs_1) as the words a link reads by.
const TOKENS: Record<string, string> = {
  art: "article",
  sec: "section",
  chap: "chapter",
  dvs: "division",
  subdvs: "subdivision",
  sch: "schedule",
  sched: "schedule",
};

const encoder = new TextEncoder();

export function byteLength(text: string): number {
  return encoder.encode(text).length;
}

const squeeze = (value: string | null | undefined) =>
  (value ?? "").replace(/\s+/g, " ").trim();

// A text's nodes, or none where they cannot be trusted to describe its words: a text that is not the
// length the data path states, and spans that run past the end, run backwards, come out of order
// or cut a character in two. The text is then shown plain.
export function nodesFor(
  version: TextVersion,
  nodes: TextNode[] | undefined | null,
): TextNode[] {
  if (!nodes?.length) return [];
  const bytes = encoder.encode(version.canonical_text);
  if (bytes.length !== version.bytes) return [];
  const boundary = (at: number) =>
    at === bytes.length || (bytes[at] & 0xc0) !== 0x80;
  const sound = nodes.every(
    (node, index) =>
      Number.isInteger(node.start_byte) &&
      Number.isInteger(node.end_byte) &&
      node.start_byte >= 0 &&
      node.start_byte < node.end_byte &&
      node.end_byte <= bytes.length &&
      boundary(node.start_byte) &&
      boundary(node.end_byte) &&
      (index === 0 || nodes[index - 1].start_byte <= node.start_byte),
  );
  return sound ? nodes : [];
}

type Block = { text: string; start: number; end: number };

// The text cut at its blank lines. Blocks and gaps alternate; joined, they are the text.
function cut(text: string): ({ gap: string } | Block)[] {
  const parts: ({ gap: string } | Block)[] = [];
  const breaks = /\n{2,}|^\n+|\n+$/g;
  let at = 0;
  let byte = 0;
  const block = (words: string) => {
    if (!words) return;
    const length = byteLength(words);
    parts.push({ text: words, start: byte, end: byte + length });
    byte += length;
  };
  for (const found of text.matchAll(breaks)) {
    block(text.slice(at, found.index));
    parts.push({ gap: found[0] });
    byte += found[0].length; // line feeds are one byte each
    at = found.index + found[0].length;
  }
  block(text.slice(at));
  return parts;
}

// A block cut again where an article or a section opens inside it. The line feeds before one are a gap.
function cutAt(block: Block, starts: number[]): ({ gap: string } | Block)[] {
  const bytes = encoder.encode(block.text);
  const words = new TextDecoder();
  const out: ({ gap: string } | Block)[] = [];
  let from = 0;
  for (const to of [...starts.map((at) => at - block.start), bytes.length]) {
    let end = to;
    if (to < bytes.length) while (end > from && bytes[end - 1] === 0x0a) end--;
    // An opening quotation mark or a bracket stays with the words it opens.
    if (to < bytes.length && !/[\p{L}\p{N}]/u.test(words.decode(bytes.subarray(from, end))))
      continue;
    if (end > from)
      out.push({
        text: words.decode(bytes.subarray(from, end)),
        start: block.start + from,
        end: block.start + end,
      });
    if (end < to) out.push({ gap: "\n".repeat(to - end) });
    from = to;
  }
  return out;
}

// Whether a block is the node's heading as printed: its number and heading on one line ("Article 2:
// Definition of terms"), its number alone ("ARTICLE 1", the heading on the next line), or its
// heading alone (a section's margin note, printed above "1. This Act …").
function headingOf(
  words: string,
  node: TextNode,
): "both" | "label" | "heading" | null {
  const text = squeeze(words);
  const label = squeeze(node.label);
  const heading = squeeze(node.heading);
  if (!text) return null;
  if (label && heading && text.startsWith(label) && text.endsWith(heading)) {
    const between = text.length - label.length - heading.length;
    if (between >= 0 && between <= 6) return "both";
  }
  if (heading && text === heading) return "heading";
  if (
    label &&
    text.startsWith(label) &&
    /^[\s.:—–-]{0,3}$/.test(text.slice(label.length))
  )
    return "label";
  return null;
}

/** The id a part's block takes on the page, from its locator: also what a link to it names. */
export function anchorForLocator(locator: string): string {
  return anchorFor({ locator } as TextNode);
}

function anchorFor(node: TextNode): string {
  const id = (node.locator ?? node.kind)
    .toLowerCase()
    .split("__")
    .map((token) => {
      const [name, ...rest] = token.split("_");
      return [TOKENS[name] ?? name, ...rest].join("-");
    })
    .join("-")
    .replace(/[^a-z0-9-]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return id || "part";
}

function tableRows(words: string): string[][] {
  return words.split("\n").map((row) => row.split("\t"));
}

// A table as oa-text-1 writes one: a block of rows, the same number of tabs in each. Rwandan laws'
// tables have no node of their own, so the block's shape is all that tells them.
function isGrid(words: string): boolean {
  const tabs = words.split("\n").map((row) => row.split("\t").length - 1);
  return tabs[0] > 0 && tabs.every((count) => count === tabs[0]);
}

// Whether a printed table of contents is folded away until asked for: a long one that the Contents
// lists again. A short one stays open, and so does one the Contents cannot stand in for, such as a
// text whose structure put its whole body under "contents".
export function foldsAway(printedBlocks: number, entries: number): boolean {
  return printedBlocks > 12 && entries > 0 && printedBlocks <= 2 * entries + 10;
}

// A heading is short. The longest real ones among the local Rwandan and Nigerian readings run to 199
// characters for an article or section and 253 for a chapter; past these limits the "heading" is a
// whole paragraph that a reading took for one ("SECTION 2. The United Nations, its property and
// assets wherever located …"), and capitals across ten lines are harder to read than the text.
function headingLimit(kind: string): number {
  if (PROVISIONS.has(kind)) return 200;
  return PARTS.has(kind) ? 300 : Infinity;
}

// The text's pieces in reading order and its contents. `nodes` are one version's (nodesFor).
export function layoutText(text: string, nodes: TextNode[]): Laid {
  const whole = cut(text);
  // Read in the order sent. For each node, from the nodes that hold it (those before it whose span
  // contains its own): whether it is in the printed table of contents, and its heading's level.
  const ordered = nodes;
  const inContents = new Map<TextNode, boolean>();
  const levelOf = new Map<TextNode, number>();
  const holding: TextNode[] = [];
  for (const node of ordered) {
    while (
      holding.length &&
      holding[holding.length - 1].end_byte <= node.start_byte
    )
      holding.pop();
    const around = holding.filter((at) => at.end_byte >= node.end_byte);
    inContents.set(
      node,
      PRINTED_CONTENTS.has(node.kind) ||
        around.some((at) => PRINTED_CONTENTS.has(at.kind)),
    );
    levelOf.set(
      node,
      Math.min(
        6,
        3 +
          around.filter((at) => PARTS.has(at.kind) || PROVISIONS.has(at.kind))
            .length,
      ),
    );
    holding.push(node);
  }
  const printed = (node: TextNode) => inContents.get(node) ?? false;
  const listed = (node: TextNode) =>
    (PROVISIONS.has(node.kind) || PARTS.has(node.kind)) && !printed(node);

  // A table is one block whatever opens in it: its lines are its rows.
  const tables = ordered.filter((node) => node.kind === "table");
  const cuts = ordered.filter(
    (node) => PROVISIONS.has(node.kind) && !printed(node),
  );
  let cutting = 0;
  const parts = whole.flatMap((part) => {
    if ("gap" in part) return [part];
    const inside: number[] = [];
    for (; cutting < cuts.length; cutting++) {
      const at = cuts[cutting].start_byte;
      if (at >= part.end) break;
      if (at > part.start && at !== inside[inside.length - 1]) inside.push(at);
    }
    const table =
      isGrid(part.text) ||
      tables.some((t) => t.start_byte < part.end && t.end_byte > part.start);
    return inside.length && !table ? cutAt(part, inside) : [part];
  });
  const blocks = parts.filter((part): part is Block => !("gap" in part));

  // The nodes that open in each block, in document order, and whether at its first byte.
  const opening = new Map<Block, { node: TextNode; exact: boolean }[]>();
  let from = 0;
  for (const node of ordered) {
    while (from < blocks.length && blocks[from].end <= node.start_byte) from++;
    const block = blocks[from];
    if (!block || block.start >= node.end_byte) continue;
    if (!opening.has(block)) opening.set(block, []);
    opening.get(block)!.push({ node, exact: node.start_byte <= block.start });
  }

  const used = new Set<string>();
  const anchor = (wanted: string) => {
    let id = wanted;
    for (let n = 2; used.has(id); n++) id = `${wanted}-${n}`;
    used.add(id);
    return id;
  };

  const pieces: Piece[] = [];
  const others = new Map<string[], TextNode[]>(); // each piece's `inner`, and the parts it is to name
  const contents: Entry[] = [];
  const open: TextNode[] = []; // the nodes around the block being laid, outermost first
  let next = 0;
  // A node whose number stood alone, waiting for its heading on the next line.
  let due: { node: TextNode; entry: Entry | null } | null = null;

  for (const part of parts) {
    if ("gap" in part) {
      pieces.push({ type: "gap", text: part.gap });
      continue;
    }
    const block = part;
    // The nodes that hold this block: they start at or before it and end after its first byte.
    while (open.length && open[open.length - 1].end_byte <= block.start)
      open.pop();
    for (; next < ordered.length; next++) {
      if (ordered[next].start_byte > block.start) break;
      if (ordered[next].end_byte > block.start) open.push(ordered[next]);
    }
    const owner: TextNode | undefined = open[open.length - 1];
    const inPrinted = open.some((at) => PRINTED_CONTENTS.has(at.kind));
    const starts = opening.get(block) ?? [];

    // The anchor: the outermost listed node that opens here. Others opening here share it.
    const linked = starts
      .filter(({ node }) => listed(node))
      .map(({ node }) => node);
    const id = linked.length ? anchor(anchorFor(linked[0])) : null;
    const inner: string[] = [];
    others.set(
      inner,
      starts
        .map(({ node }) => node)
        .filter((node) => node !== linked[0] && (listed(node) || (node.depth && node.locator && !printed(node)))),
    );

    // The heading: the first node opening at this block's first byte whose heading it is.
    let headed: { node: TextNode; how: "both" | "label" | "heading" } | null =
      null;
    // A paragraph a reading took for a heading: set as the text it is, listed by its number.
    const overlong = new Set<TextNode>();
    for (const { node, exact } of starts) {
      if (!exact || !HEADED.has(node.kind)) continue;
      if (node.kind !== "contents" && printed(node)) continue;
      const how = headingOf(block.text, node);
      if (how && squeeze(block.text).length > headingLimit(node.kind)) {
        overlong.add(node);
        continue;
      }
      if (how) {
        headed = { node, how };
        break;
      }
    }
    const waited = due;
    due = null;

    const entries = new Map<TextNode, Entry>();
    for (const node of linked) {
      const entry = {
        id: id!,
        label: (overlong.has(node)
          ? [squeeze(node.label)]
          : [squeeze(node.label), squeeze(node.heading)]
        )
          .filter(Boolean)
          .join(" "),
        part: PARTS.has(node.kind),
      };
      entries.set(node, entry);
      contents.push(entry);
    }

    const level = (node: TextNode) => levelOf.get(node) ?? 3;
    const rank = (node: TextNode) => RANKS[node.kind] ?? 3;

    if (headed) {
      const { node, how } = headed;
      const entry = entries.get(node) ?? null;
      const label = squeeze(node.label);
      const words = squeeze(block.text);
      // Listed as printed where the line holds the number; a margin note is listed after its number.
      if (entry)
        entry.label = how === "heading" && label ? `${label} ${words}` : words;
      if (how === "label" && squeeze(node.heading)) due = { node, entry };
      pieces.push({
        type: "heading",
        text: block.text,
        id,
        inner,
        kind: node.kind,
        level: level(node),
        rank: rank(node),
        printed: inPrinted,
      });
      continue;
    }
    if (
      waited &&
      !starts.length &&
      block.start < waited.node.end_byte &&
      squeeze(block.text) === squeeze(waited.node.heading)
    ) {
      if (waited.entry)
        waited.entry.label = `${squeeze(waited.node.label)} ${squeeze(block.text)}`;
      pieces.push({
        type: "heading",
        text: block.text,
        id: null,
        inner,
        kind: waited.node.kind,
        level: level(waited.node),
        rank: rank(waited.node),
        printed: inPrinted,
      });
      continue;
    }
    for (const entry of entries.values())
      if (!entry.label)
        entry.label = squeeze(block.text).slice(0, 80) || "Untitled";

    const captioned =
      owner?.kind === "table" && squeeze(block.text) !== squeeze(owner.heading);
    if (captioned || isGrid(block.text)) {
      pieces.push({
        type: "table",
        text: block.text,
        id,
        inner,
        rows: tableRows(block.text),
        states: (captioned && owner?.cell_states) || {},
        printed: inPrinted,
      });
      continue;
    }
    // A provision that opens with its number and its words: the number is set apart.
    const provision = starts.find(
      ({ node, exact }) => exact && PROVISIONS.has(node.kind) && !printed(node),
    );
    const number = provision ? (provision.node.label ?? "").trim() : "";
    let lead = 0;
    if (number && number.length <= 6 && block.text.startsWith(number)) {
      // The space after the number, or the dash the Gazette prints before a first subsection ("3.—(1)").
      const space = /^[ \t]*(?:[—–-][ \t]*(?=\())?/.exec(block.text.slice(number.length))![0]
        .length;
      if (block.text.length > number.length + space)
        lead = number.length + space;
    }
    pieces.push({
      type: "paragraph",
      text: block.text,
      id,
      inner,
      // Set in as far as the innermost indentation node that holds the block says.
      depth: Math.min(
        3,
        Math.max(0, [...open].reverse().find((at) => at.depth)?.depth ?? 0),
      ),
      lead,
      printed: inPrinted,
    });
  }
  // Named last, so that none takes the id of a part that has a piece of its own.
  for (const [inner, held] of others)
    for (const node of held) {
      const id = anchorFor(node);
      if (used.has(id)) continue;
      used.add(id);
      inner.push(id);
    }
  for (const entry of contents) entry.label = shortened(entry.label);
  return { pieces, contents };
}

const PART_ADDRESS =
  /^(article|section|subsection|title|part|chapter|division|subdivision|schedule|annex|para|subpara)-/;

// Where an address that names a part of the text opens: null where it names none, or one that is here;
// else the part it asked for and the nearest one around it that the text has ("section-6-para-z" opens
// section 6).
export function missingPart(
  asked: string,
  laid: Laid | null,
): { asked: string; nearest: string | null } | null {
  if (!PART_ADDRESS.test(asked)) return null;
  const ids = new Set(
    laid?.pieces.flatMap((piece) =>
      piece.type === "gap" ? [] : [piece.id ?? "", ...piece.inner],
    ),
  );
  if (ids.has(asked)) return null;
  let nearest = asked;
  while (nearest && !ids.has(nearest))
    nearest = nearest.slice(0, Math.max(0, nearest.lastIndexOf("-")));
  return { asked, nearest: nearest || null };
}

// A long Contents entry, cut at a word.
function shortened(label: string, limit = ENTRY_LIMIT): string {
  if (label.length <= limit) return label;
  const head = label.slice(0, limit);
  const space = head.lastIndexOf(" ");
  return (space > limit / 2 ? head.slice(0, space) : head) + "…";
}

// What the record states about its languages (PRD-10), as `reader-1` sends it: its own rule where
// its language versions differ, when it states one, and what each language version is worth as law,
// where it states that.
export type LanguageRule = {
  rule: string;
  prevails?: string | null; // the language whose version prevails, when the rule names one
  provision?: string | null; // where the rule is stated: "Article 42"
};
export type Edition = { language: string; authority: string };

// The rule's own words are shown only where it names no language, cut at a word past this length.
const RULE_LIMIT = 400;
// Each authority a record can state, in the order the page says them: for one language, for several.
const AUTHORITIES: [string, string, string][] = [
  ["authoritative", "is the authoritative text", "are the authoritative texts"],
  [
    "equally_authentic",
    "is one of several equally authentic texts",
    "are equally authentic",
  ],
  [
    "official_translation",
    "is an official translation",
    "are official translations",
  ],
  [
    "unofficial_translation",
    "is an unofficial translation",
    "are unofficial translations",
  ],
  [
    "machine_translation",
    "is a machine translation",
    "are machine translations",
  ],
];

// The same language, whatever its case; "rw" is also the language of a text in "rw-RW".
function speaks(tag: string | null | undefined, language: string): boolean {
  const have = (tag ?? "").toLowerCase();
  const want = language.toLowerCase();
  return have === want || have.startsWith(want + "-");
}

// The sentences the record page shows under its language switch: the record's own statements in
// the record's terms, and none where it states nothing. Nothing here looks at the text that is open,
// so the page can never present the language it opens as the one that prevails; and "prevails" is
// said only where the record's rule names the language, never worked out from an authority.
// `languages` are the languages of the record's public texts; `name` gives a language's name, or
// null where the site has none, and its code is shown then, as the switch shows it.
export function languageStatement(
  rule: LanguageRule | null | undefined,
  editions: Edition[] | null | undefined,
  languages: (string | null | undefined)[],
  name: (code: string) => string | null,
): string[] {
  const named = (code: string) => name(code) ?? code;
  const said: string[] = [];
  if (rule?.rule) {
    const where = rule.provision ? ` (${rule.provision})` : "";
    if (rule.prevails) {
      const prevails = rule.prevails;
      said.push(
        `Where the language versions differ, the ${named(prevails)} version prevails${where}.`,
      );
      if (!languages.some((language) => speaks(language, prevails)))
        said.push(`This record has no ${named(prevails)} text.`);
    } else
      said.push(
        `On differences between the language versions, this record states: “${shortened(rule.rule, RULE_LIMIT)}”${where}`,
      );
  }
  for (const [authority, one, several] of AUTHORITIES) {
    const of = (editions ?? [])
      .filter((edition) => edition.authority === authority)
      .map((edition) => named(edition.language));
    if (!of.length) continue;
    const listed =
      of.length === 1
        ? of[0]
        : of.slice(0, -1).join(", ") + " and " + of[of.length - 1];
    said.push(
      of.length === 1
        ? `The ${listed} version ${one}.`
        : `The ${listed} versions ${several}.`,
    );
  }
  return said;
}
