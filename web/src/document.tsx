// A reviewed legal document as the public reads it: headings, numbered provisions, margin notes
// as provision titles, character formatting and tables, page by page. Text is rendered as React
// text, never as HTML.

import { useCallback, useEffect, useState, type ReactNode } from "react";
import { ChevronRight, FileText, Link2 } from "lucide-react";
import {
  DetailsPanels,
  KeyFacts,
  ReviewPanel,
  SourcePanel,
  citationFor,
  kindOf,
  summaryOf,
  titleOf,
  type DetailsStatus,
  type Provenance,
  type Provision,
  type ReviewRecord,
  type Step,
  type View,
} from "./details";
import { DocumentTools, copyText, type DownloadLink } from "./tools";
import {
  jurisdictionName,
  PageTitle,
  SourceRecord,
  type RightsRecord,
  type Source,
  LANGUAGE_NAMES,
  type LanguageVersion,
} from "./site";

export type Mark = {
  type: "bold" | "italic" | "underline" | "superscript" | "subscript";
  start: number;
  end: number;
};

export type DocumentBlock =
  | {
      kind: "heading" | "paragraph" | "list_item";
      rank?: number | null; // a heading's rank as printed: 1 (the title) to 6
      text: string;
      marker?: string;
      level?: number | null;
      align?: "left" | "center" | "right" | "justify" | null;
      marks?: Mark[];
      notes?: string[];
    }
  | {
      kind: "table";
      caption?: string;
      caption_marks?: Mark[];
      header_rows: number;
      rows: string[][];
      spans?: [number, number, number, number][]; // merged cells: [row, column, rows, columns]
      cell_marks?: Record<string, Mark[]>; // each cell's formatting, keyed "row,column"
      // cells the reviewer could not transcribe, keyed "row,column": empty in the text
      cell_states?: Record<string, "illegible" | "unsupported">;
    };

export type DocumentPageContent = {
  page: number;
  checked: boolean;
  blocks: DocumentBlock[];
};

// Numbering as printed: "3." a section, "(1)" a subsection, "(a)" a paragraph, "(ii)" a
// sub-paragraph. A section number may be read as a separate marker or as the first words.
const DEPTH: [RegExp, number][] = [
  [/^\d{1,3}[A-Z]?\./, 0],
  [/^\(\d{1,3}[A-Z]?\)/, 1],
  [/^\([ivxl]{2,6}\)/, 3],
  [/^\([a-z]{1,2}\)/, 2],
];
// A section's number at the start of its words: "3. A person …", or "3.—(1) A person …", whose dash
// goes with the number.
const SECTION_LEAD = /^(\d{1,3}[A-Z]{0,2}\.)(?:\s*[—–-]\s*(?=\()|\s+)/;

function depthOf(lead: string): number | null {
  const text = lead.trimStart();
  for (const [pattern, depth] of DEPTH) if (pattern.test(text)) return depth;
  return null;
}

const TAGS = {
  bold: "strong",
  italic: "em",
  underline: "u",
  superscript: "sup",
  subscript: "sub",
} as const;

function Formatted({ text, marks = [] }: { text: string; marks?: Mark[] }) {
  if (!marks.length) return <>{text}</>;
  const cuts = [
    ...new Set([0, text.length, ...marks.flatMap((m) => [m.start, m.end])]),
  ]
    .filter((cut) => cut >= 0 && cut <= text.length)
    .sort((a, b) => a - b);
  return (
    <>
      {cuts.slice(0, -1).map((from, i) => {
        const to = cuts[i + 1];
        let piece: ReactNode = text.slice(from, to);
        for (const mark of marks)
          if (mark.start <= from && mark.end >= to) {
            const Tag = TAGS[mark.type];
            piece = <Tag>{piece}</Tag>;
          }
        return <span key={from}>{piece}</span>;
      })}
    </>
  );
}

// A section and its first subsection read as one number ("29. (1)", or as the Gazette prints it,
// "29.—(1)"): the section is the number, and "(1)" begins its words, as the published structure
// reads it.
const SECTION_AND_SUBSECTION =
  /^(\d{1,3}[A-Z]{0,2}\.)\s*(?:[—–-]\s*)?(\(\d{1,3}[A-Z]?\))$/;

// Splits a provision's number from its words, moving formatting with the words.
function split(block: Extract<DocumentBlock, { text: string }>) {
  const text = block.text ?? "";
  if (block.marker) {
    const both = SECTION_AND_SUBSECTION.exec(block.marker.trim());
    if (!both) {
      // "3.—" with "(1) …" as the words: the dash is printing, the number is "3.".
      const dashed = /^(\d{1,3}[A-Z]{0,2}\.)\s*[—–-]$/.exec(block.marker.trim());
      return { lead: dashed ? dashed[1] : block.marker.trim(), text, marks: block.marks };
    }
    const opening = both[2] + " ";
    const marks = block.marks?.map((m) => ({
      ...m,
      start: m.start + opening.length,
      end: m.end + opening.length,
    }));
    return { lead: both[1], text: opening + text, marks };
  }
  const match = SECTION_LEAD.exec(text);
  if (!match) return { lead: null, text, marks: block.marks };
  const cut = match[0].length;
  const marks = (block.marks ?? [])
    .map((m) => ({
      ...m,
      start: Math.max(m.start, cut) - cut,
      end: m.end - cut,
    }))
    .filter((m) => m.end > m.start);
  return { lead: match[1], text: text.slice(cut), marks };
}

type Entry = { id: string; label: string; heading: boolean };

// A heading as printed: its number, if it has one ("Article One:"), then its words.
function headingWords(block: Extract<DocumentBlock, { text: string }>) {
  return [block.marker?.trim(), (block.text ?? "").trim()]
    .filter(Boolean)
    .join(" ");
}

// An article's number as printed, in any of the languages read so far ("Article One:", "Article
// premier :", "Ingingo ya mbere:", "Article 2:", "Ingingo ya 3:"), as the number it links by.
const ARTICLE =
  /^(?:article|ingingo)\s*(?:ya\s*)?(\d+|one|first|premier|premi[eè]re|mbere)\b/i;

function articleOf(block: Extract<DocumentBlock, { text: string }>) {
  const match = ARTICLE.exec(block.marker?.trim() ?? "");
  if (!match) return null;
  return /^\d+$/.test(match[1]) ? String(Number(match[1])) : "1";
}

// Whether the document's provisions are numbered headings ("Article 2:" over "Taxes covered by
// this Law"), as Rwandan laws print them, rather than sections titled by margin notes.
function byHeadings(pages: DocumentPageContent[]) {
  const blocks = pages.flatMap((page) => page.blocks);
  return (
    !blocks.some(
      (b) => b.kind !== "table" && b.notes?.length && sectionOf(b),
    ) && blocks.some((b) => b.kind === "heading" && b.marker?.trim())
  );
}

// The document's blocks laid out with stable anchors, and its contents: Parts and the titled
// sections under them. A heading with no titled section after it (as in an arrangement of
// sections) is left out of the contents. "#section-4" belongs to section 4 itself, not to its
// line in an arrangement of sections, so titled sections claim their anchors first.
//
// Where the provisions are numbered headings, the contents is every numbered heading ("#article-2"
// where the number reads as an article's) and every unnumbered heading below the title's rank
// (titles, chapters, sections), in reading order. A heading printed as a number alone is listed
// by its number: the words read after it are its title in some laws, its first sentence in others.
function sectionOf(block: DocumentBlock) {
  if (block.kind === "table" || block.kind === "heading") return null;
  const { lead } = split(block);
  return lead !== null && depthOf(lead) === 0 ? lead : null;
}

// What a cell the reviewer could not transcribe says in place of its words.
const CELL_STATES = {
  illegible: "Illegible in the original",
  unsupported: "Not text: not transcribed",
};

// A table's merged cells as printed: each one's extent, and the positions it covers.
function merges(spans: [number, number, number, number][] = []) {
  const extent = new Map<string, [number, number]>();
  const covered = new Set<string>();
  for (const [r, c, rows, columns] of spans) {
    extent.set(`${r},${c}`, [rows, columns]);
    for (let dr = 0; dr < rows; dr++)
      for (let dc = 0; dc < columns; dc++)
        if (dr || dc) covered.add(`${r + dr},${c + dc}`);
  }
  return { extent, covered };
}

function layout(pages: DocumentPageContent[]) {
  const titledNumbers = new Set(
    pages.flatMap((page) =>
      page.blocks
        .filter((block) => block.kind !== "table" && block.notes?.length)
        .map(sectionOf)
        .filter((section) => section !== null),
    ),
  );
  const used = new Set<string>();
  const anchor = (wanted: string) => {
    let id = wanted;
    for (let n = 2; used.has(id); n++) id = `${wanted}-${n}`;
    used.add(id);
    return id;
  };
  const articles = byHeadings(pages);
  const contents: Entry[] = [];
  let pendingHeading: Entry | null = null;
  const laid = pages.map((page) => ({
    ...page,
    items: page.blocks.map((block, index) => {
      const key = `${page.page}-${index}`;
      if (block.kind === "table")
        return {
          key,
          block,
          id: null,
          lead: null,
          section: null,
          titled: false,
          article: null,
        };
      if (block.kind === "heading" && !headingWords(block))
        // An emptied heading has nothing to show or list, and never displaces the Part before it.
        return {
          key,
          block,
          id: null,
          lead: null,
          section: null,
          titled: false,
          article: null,
        };
      if (block.kind === "heading" && articles && block.marker?.trim()) {
        const article = articleOf(block);
        const id = anchor(article ? "article-" + article : "part-" + key);
        const label = (block.text ?? "").trim()
          ? headingWords(block)
          : block.marker.trim().replace(/\s*[:.]$/, "");
        contents.push({ id, label, heading: false });
        return {
          key,
          block,
          id,
          lead: null,
          section: null,
          titled: false,
          article,
        };
      }
      if (block.kind === "heading") {
        const id = anchor("part-" + key);
        const entry = { id, label: headingWords(block), heading: true };
        if (!articles) pendingHeading = entry;
        else if (block.rank !== 1) contents.push(entry);
        return {
          key,
          block,
          id,
          lead: null,
          section: null,
          titled: false,
          article: null,
        };
      }
      const parts = split(block);
      const section = sectionOf(block);
      const titled = section !== null && Boolean(block.notes?.length);
      const id =
        section && (titled || !titledNumbers.has(section))
          ? anchor("section-" + section.replace(/\.$/, ""))
          : null;
      if (titled && id) {
        if (pendingHeading) contents.push(pendingHeading);
        pendingHeading = null;
        contents.push({
          id,
          label: `${section} ${block.notes![0]}`,
          heading: false,
        });
      }
      return { key, block, id, lead: parts, section, titled, article: null };
    }),
  }));
  return { laid, contents };
}

function scrollTo(id: string) {
  const target = document.getElementById(id);
  target?.scrollIntoView({ block: "start" });
  target?.focus({ preventScroll: true });
}

// A law's language versions, the one prevailing in a conflict marked as such.
export function LanguageSwitch({
  versions,
  current,
  href,
  view,
}: {
  versions: LanguageVersion[];
  current: string;
  href: (id: string) => string;
  view: View;
}) {
  const rows =
    (view.values["expressions"] as {
      language?: string;
      authority?: string;
    }[]) || [];
  const prevails = rows.find(
    (row) => row.authority === "authoritative",
  )?.language;
  return (
    <nav className="doc-languages" aria-label="Language versions">
      {versions.map((version) => (
        <a
          key={version.id}
          href={href(version.id)}
          lang={version.language}
          hrefLang={version.language}
          title={version.title}
          aria-current={version.id === current ? "page" : undefined}
          className={version.id === current ? "current" : undefined}
        >
          {LANGUAGE_NAMES[version.language] || version.language}
          {version.language === prevails ? (
            <span className="doc-languages-note">prevails</span>
          ) : null}
        </a>
      ))}
    </nav>
  );
}

export function DocumentText({
  pages,
  lang,
  markUnchecked = false,
  onProvisionLink,
}: {
  pages: DocumentPageContent[];
  lang?: string;
  markUnchecked?: boolean;
  onProvisionLink?: (provision: Provision, anchor: string) => void;
}) {
  const { laid } = layout(pages);
  return (
    <div className="doc-text" lang={lang}>
      {laid.map((page) => (
        <div
          key={page.page}
          className={
            "doc-pageblock" +
            (markUnchecked && !page.checked ? " doc-unchecked" : "")
          }
        >
          <div className="doc-page" id={"page-" + page.page} tabIndex={-1}>
            <span>Page {page.page}</span>
            {markUnchecked && !page.checked ? (
              <span className="doc-page-flag">not yet checked</span>
            ) : null}
          </div>
          {page.items.map((item) => {
            const { block } = item;
            if (block.kind === "table")
              return (
                <div
                  key={item.key}
                  className="reader-table"
                  role="region"
                  aria-label={block.caption || "Table"}
                  tabIndex={0}
                >
                  <table>
                    {block.caption ? (
                      <caption>
                        <Formatted
                          text={block.caption}
                          marks={block.caption_marks}
                        />
                      </caption>
                    ) : null}
                    <tbody>
                      {block.rows.map((row, r) => (
                        <tr key={r}>
                          {row.map((cell, c) => {
                            const { covered, extent } = merges(block.spans);
                            if (covered.has(`${r},${c}`)) return null;
                            const [rowSpan, colSpan] = extent.get(
                              `${r},${c}`,
                            ) ?? [1, 1];
                            const state = block.cell_states?.[`${r},${c}`];
                            const words = (
                              <>
                                {state ? (
                                  <span className="cell-state">
                                    {CELL_STATES[state]}
                                  </span>
                                ) : null}
                                <Formatted
                                  text={cell}
                                  marks={block.cell_marks?.[`${r},${c}`]}
                                />
                              </>
                            );
                            return r < block.header_rows ? (
                              <th
                                key={c}
                                scope="col"
                                rowSpan={rowSpan}
                                colSpan={colSpan}
                                data-state={state}
                              >
                                {words}
                              </th>
                            ) : (
                              <td
                                key={c}
                                rowSpan={rowSpan}
                                colSpan={colSpan}
                                data-state={state}
                              >
                                {words}
                              </td>
                            );
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              );
            const align = block.align ? " doc-align-" + block.align : "";
            if (block.kind === "heading" && !headingWords(block)) return null;
            if (block.kind === "heading") {
              // Set by its rank as printed; a heading with no rank as rank 3.
              const rank =
                block.rank && block.rank >= 1 && block.rank <= 6
                  ? " doc-rank-" + block.rank
                  : "";
              const number = block.marker?.trim();
              return (
                <h2
                  key={item.key}
                  id={item.id ?? undefined}
                  tabIndex={-1}
                  className={"doc-heading" + rank + align}
                >
                  {number ? <span className="doc-num">{number}</span> : null}
                  {number && (block.text ?? "").trim() ? " " : null}
                  <Formatted text={block.text ?? ""} marks={block.marks} />
                  {onProvisionLink && item.article && item.id ? (
                    <button
                      type="button"
                      className="doc-permalink"
                      aria-label={`Copy a link to article ${item.article}`}
                      title="Copy a link to this article"
                      onClick={() =>
                        onProvisionLink(
                          { kind: "article", number: item.article! },
                          item.id!,
                        )
                      }
                    >
                      <Link2 size={15} />
                    </button>
                  ) : null}
                </h2>
              );
            }
            const parts = item.lead!;
            const level = block.level ?? depthOf(parts.lead ?? parts.text) ?? 0;
            if (item.section && item.titled) {
              // A section's first margin note is its title, as legislation reads on the web;
              // further notes (often cross-references) stay beside it in small type.
              const [title, ...more] = block.notes!;
              return (
                <section key={item.key} className="doc-section">
                  <h3 id={item.id ?? undefined} tabIndex={-1}>
                    <span className="doc-num">{item.section}</span>
                    {title}
                    {onProvisionLink && item.id ? (
                      <button
                        type="button"
                        className="doc-permalink"
                        aria-label={`Copy a link to section ${item.section}`}
                        title="Copy a link to this section"
                        onClick={() =>
                          onProvisionLink(
                            {
                              kind: "section",
                              number: item.section!.replace(/\.$/, ""),
                            },
                            item.id!,
                          )
                        }
                      >
                        <Link2 size={15} />
                      </button>
                    ) : null}
                  </h3>
                  {more.length ? (
                    <p className="doc-note-more">{more.join(" · ")}</p>
                  ) : null}
                  <p className={"doc-p doc-lvl0" + align}>
                    <Formatted text={parts.text} marks={parts.marks} />
                  </p>
                </section>
              );
            }
            return (
              <div key={item.key}>
                {block.notes?.length ? (
                  <p className="doc-note">{block.notes.join(" ")}</p>
                ) : null}
                <p
                  id={item.id ?? undefined}
                  className={
                    `doc-p doc-lvl${level}` +
                    (item.section ? " doc-hang" : "") +
                    align
                  }
                >
                  {parts.lead !== null ? (
                    <span className="doc-num">{parts.lead} </span>
                  ) : null}
                  <Formatted text={parts.text} marks={parts.marks} />
                </p>
              </div>
            );
          })}
        </div>
      ))}
    </div>
  );
}

export function DocumentContents({ pages }: { pages: DocumentPageContent[] }) {
  const { contents } = layout(pages);
  if (!contents.length) return null;
  return (
    <nav className="info-panel doc-contents" aria-label="Contents">
      <h3>Contents</h3>
      <ol>
        {contents.map((entry) => (
          <li
            key={entry.id}
            className={entry.heading ? "doc-contents-part" : ""}
          >
            <a
              href={"#" + entry.id}
              onClick={(event) => {
                // The site uses hash routing; move to the provision instead of changing route.
                event.preventDefault();
                scrollTo(entry.id);
              }}
            >
              {entry.label}
            </a>
          </li>
        ))}
      </ol>
    </nav>
  );
}

// The page a reader reaches from a search result.
export function DocumentPage({
  source,
  rights,
  pages,
  contentHash,
  detailsHash,
  view,
  making,
  details,
  provenance,
  review,
  downloads = [],
  approved = false,
  linkTo,
  markUnchecked = false,
  versions = [],
  versionHref,
}: {
  source: Source;
  rights?: RightsRecord;
  pages: DocumentPageContent[];
  contentHash?: string;
  detailsHash?: string | null;
  view: View;
  making: Step[];
  details: DetailsStatus;
  provenance: Provenance;
  review: ReviewRecord;
  downloads?: DownloadLink[];
  approved?: boolean;
  linkTo: (query?: string) => string; // this page's address, optionally at a section or article
  markUnchecked?: boolean;
  versions?: LanguageVersion[]; // the law's other language versions, each its own page
  versionHref?: (id: string) => string;
}) {
  const s = source;
  const [notice, setNotice] = useState("");
  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(""), 6000);
    return () => clearTimeout(timer);
  }, [notice]);
  const textRoot = useCallback(() => document.querySelector(".doc-text"), []);
  const citation = citationFor(view, s);
  // A law printed in several languages shares one record; each version shows its own title.
  const title = versions.length > 1 ? s.title : titleOf(view, s);
  return (
    <div className="page doc-page-view">
      <a className="breadcrumb" href="#/browse">
        Catalogue <ChevronRight size={14} />{" "}
        {jurisdictionName(s.jurisdiction_id)}
      </a>
      <PageTitle
        label={kindOf(view).toUpperCase() + " · " + citation}
        title={title}
        lang={s.language}
      >
        {summaryOf(view) || s.catalogue_note}
      </PageTitle>
      <KeyFacts view={view} making={making} approved={approved} />
      <div className="doc-overview">
        <DetailsPanels view={view} making={making} />
      </div>
      <div className="reader-grid">
        <article className="reader doc-reader">
          <div className="reader-bar">
            <FileText size={18} /> Source text{" "}
            <span className="badge green">Open full text</span>
          </div>
          {versions.length > 1 && versionHref ? (
            <LanguageSwitch
              versions={versions}
              current={s.id}
              href={versionHref}
              view={view}
            />
          ) : null}
          <DocumentTools
            citation={citation}
            pageUrl={linkTo()}
            downloads={downloads}
            textRoot={textRoot}
            provisions={byHeadings(pages) ? "article" : "section"}
          />
          <DocumentText
            pages={pages}
            lang={s.language}
            markUnchecked={markUnchecked}
            onProvisionLink={async (provision, anchor) => {
              const { kind, number } = provision;
              const url = linkTo(kind + "=" + encodeURIComponent(number));
              const copied = await copyText(url);
              setNotice(
                copied
                  ? `Copied a link to ${kind} ${number} (${citationFor(view, s, provision)})`
                  : `Link to ${kind} ${number}: ${url}`,
              );
              document.getElementById(anchor)?.focus({ preventScroll: true });
            }}
          />
          {contentHash ? <p className="hash">SHA-256 {contentHash}</p> : null}
        </article>
        <aside className="doc-aside">
          <DocumentContents pages={pages} />
          <ReviewPanel
            review={review}
            details={details}
            contentHash={contentHash}
            detailsHash={detailsHash}
          />
          <SourcePanel view={view} provenance={provenance} />
          <SourceRecord source={s} rights={rights} />
          {provenance.rights_basis ? (
            <p className="doc-panel-note doc-rights-basis">
              Proposed rights basis, pending rights review:{" "}
              {provenance.rights_basis}
            </p>
          ) : null}
        </aside>
      </div>
      <p className="doc-notice" role="status" hidden={!notice}>
        {notice}
      </p>
    </div>
  );
}
