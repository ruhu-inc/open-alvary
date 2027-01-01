// Pieces of the public site shared by the site itself and the review workbench's preview of it,
// so the preview shows exactly what readers will see.

import { NumberRow } from "./made";
import React, { createContext, useContext } from "react";
import { ArrowRight, ArrowUpRight, Menu, X } from "lucide-react";
import { safeDecode } from "./safe";

export type Project = {
  repository_url?: string;
  maintainer?: string;
  contact_email?: string;
  metadata_licence?: string;
};
export const ProjectContext = createContext<Project>({});

// The jurisdictions the corpus covers, by name; any other is shown by its code.
const JURISDICTION_NAMES: Record<string, string> = {
  ng: "Nigeria",
  rw: "Rwanda",
};

export function jurisdictionName(id: string): string {
  if (JURISDICTION_NAMES[id]) return JURISDICTION_NAMES[id];
  // A country this site holds nothing for is still told by its name, never by a code.
  if (/^[a-z]{2}$/i.test(id)) return new Intl.DisplayNames(["en"], { type: "region" }).of(id.toUpperCase()) ?? id.toUpperCase();
  return id.toUpperCase();
}

export type Source = {
  id: string;
  jurisdiction_id: string;
  title: string;
  citation: string;
  document_type: string;
  canonical_url: string;
  url_kind?: string; // "document" when the link is the official file itself
  status_evidence?: string | null; // where the legal status was confirmed
  legal_status: string;
  // The status as reviewers recorded it, when it says more than legal_status; when it was last checked;
  // and what the check found (legal-status plan, Phase 2A).
  legal_status_detail?: string | null;
  status_as_of?: string | null;
  status_note?: string | null;
  // What later laws did to its words (Phase 2B): how many changes, the parts they touch, how many no text has.
  changes_to_words_put_in?: number;
  changes_summary?: { total: number; affected: string[]; affected_more: number; not_in_text: number } | null;
  rights_status: string;
  catalogue_note: string | null;
  has_full_text: boolean;
  language?: string; // the language of this text, when the law is printed in several
  summary?: string | null; // what the instrument is, in a sentence
  year?: number | null;
  authority_id?: string;
  authority_name?: string | null; // on a record page: the issuing body's name
  jurisdiction_name?: string | null;
  language_name?: string | null;
  // On a record page: each gazette or official journal issue it appeared in, as a reviewer checked it.
  publications?: Publication[] | null;
  // On a record page: what a reviewer confirmed beside the text, a treaty's standing and a regional
  // instrument's effect.
  details?: RecordDetails | null;
  treaty?: {
    adopted_by?: string;
    depositary?: string;
    entered_into_force?: Dated;
    parties?: TreatyParty[];
    parties_complete_as_of?: string;
  } | null;
  regional?: { organ: string; legal_effect: string; transposition_deadline?: string } | null;
};
export type Dated = { value?: string | null; precision?: string; printed?: string | null };
export type TreatyParty = {
  party: string;
  signed?: Dated;
  ratified?: Dated;
  acceded?: Dated;
  denounced?: Dated;
};
type Signer = { name: string; office?: string };
export type RecordDetails = {
  full_title?: string;
  number?: string;
  form: string;
  version: string;
  steps?: {
    kind: string;
    name: string;
    date?: Dated;
    by?: string;
    signed_by?: Signer;
    absent?: "not_in_source" | "unknown";
  }[];
  bill?: string;
  made_under?: string[];
  maker?: string;
  signed_by?: Signer;
  court?: { name: string; division?: string; seat?: string };
  case_numbers?: string[];
  judges?: { name: string; role: string }[];
  case_parties?: { name: string; role: string }[];
  outcome?: string[];
  not_stated?: string[];
};
/** A court as it is written out: its name, then the division and the seat where they are known. */
export const courtName = (court: RecordDetails["court"]) =>
  [court?.name, court?.division, court?.seat].filter(Boolean).join(", ") || undefined;
export type SeriesRef = { id: string; name: string; kind: string };
export type Publication = {
  series: SeriesRef;
  name?: string;
  number?: string;
  second_number?: string;
  volume?: string;
  part?: string;
  issue?: string;
  date?: string; // as precisely as printed: 2019, 2019-04 or 2019-04-30
  pages?: string;
  notice?: string;
  language?: string;
  url?: string;
};
export const SERIES_KINDS: Record<string, string> = {
  gazette: "Gazette",
  gazette_supplement: "Gazette supplement",
  journal_officiel: "Official journal",
  law_report: "Law report",
  court_record: "Court record",
};
const MONTH_NAMES = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];
// A date as precisely as it was printed: "2019", "April 2019" or "30 April 2019".
export function printedDate(value?: string | null): string {
  const match = /^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$/.exec(value ?? "");
  if (!match) return value ?? "";
  const [, year, month, day] = match;
  if (!month) return year;
  return `${day ? Number(day) + " " : ""}${MONTH_NAMES[Number(month) - 1]} ${year}`;
}
// One appearance as a reader would cite it: "Vol. 106, No. 12 (extraordinary), 30 April 2019, pp. A45–A52".
export function publicationLine(p: Publication): string {
  const issue = p.issue && p.issue !== "ordinary" ? ` (${p.issue})` : "";
  return [
    p.volume ? `Vol. ${p.volume}` : "",
    p.number ? `No. ${p.number}${issue}` : issue.trim(),
    p.part ? `Part ${p.part}` : "",
    printedDate(p.date),
    p.pages ? `pp. ${p.pages}` : "",
    p.notice ? `Notice ${p.notice}` : "",
    p.second_number ? `also numbered ${p.second_number}` : "",
  ]
    .filter(Boolean)
    .join(", ");
}

// The OpenAlvary mark: an arrowhead (a kite over two legs), drawn as an outline. Each line sits
// inside the mark's shapes, so the outer edge and gaps stay the same; small marks take the heavier
// line, which would otherwise fade. Shapes from brand/mark.py.
const MARK_LINES = {
  regular: {
    weight: 2.2,
    shapes: [
      "32,6.59 19.59,33.04 32,41.01 44.41,33.04",
      "17.56,37.37 28.81,44.31 8.31,57.1",
      "46.44,37.37 55.69,57.1 35.19,44.31",
    ],
  },
  heavy: {
    weight: 3.2,
    shapes: [
      "32,7.77 20.23,32.85 32,40.42 43.77,32.85",
      "17.78,38.09 27.86,44.31 9.48,55.78",
      "46.22,38.09 54.52,55.78 36.14,44.31",
    ],
  },
};
export function BrandMark({ size = 36 }: { size?: number }) {
  const line = MARK_LINES[size < 36 ? "heavy" : "regular"];
  return (
    <svg
      className="brand-mark"
      width={size}
      height={size}
      viewBox="0 0 64 64"
      aria-hidden="true"
      focusable="false"
    >
      <g fill="none" stroke="currentColor" strokeWidth={line.weight}>
        {line.shapes.map((points) => (
          <polygon key={points} points={points} />
        ))}
      </g>
    </svg>
  );
}

// Real page addresses (/browse, /sources/<id>) on the public site; the review workbench's preview of
// it keeps #/ addresses, so links ask which style the page they sit on uses.
export const LinkStyle = createContext<"path" | "hash">("path");
export function Link({
  to,
  ...props
}: { to: string } & React.AnchorHTMLAttributes<HTMLAnchorElement>) {
  const style = useContext(LinkStyle);
  return <a href={style === "hash" ? "#" + to : to} {...props} />;
}
// Moves the public site to another page without reloading it.
export function navigate(to: string) {
  history.pushState(null, "", to);
  window.dispatchEvent(new PopStateEvent("popstate"));
}
// Shows another page in place of this one, replacing its address (a record merged into another, D2 2026-12-06).
export function replaceAddress(to: string) {
  history.replaceState(
    null,
    "",
    location.hash.startsWith("#/") ? "#" + to : to,
  );
  window.dispatchEvent(new PopStateEvent("popstate"));
}

// Brings the address's #section into view once the page has drawn it: a page may still be loading
// its code or data, so it looks again on each frame for a few seconds. Whether there was a section.
export function scrollToAnchor(): boolean {
  const hash = location.hash;
  const id = safeDecode(hash.slice(1));
  if (!id || id.startsWith("/")) return false;
  let tries = 0;
  const look = () => {
    if (location.hash !== hash) return;
    const target = document.getElementById(id);
    if (target) target.scrollIntoView();
    else if (++tries < 180) requestAnimationFrame(look);
  };
  requestAnimationFrame(look);
  return true;
}

// Plain-language names for the record's fields.
export const DOCUMENT_TYPES: Record<string, string> = {
  constitution: "Constitution",
  act: "Act",
  regulation: "Regulation",
  judgment: "Judgment",
  gazette: "Gazette",
  guidance: "Guidance",
  treaty: "Treaty",
  other: "Other",
};
export const LEGAL_STATUS: Record<string, string> = {
  unknown: "Not yet confirmed",
  current: "In force",
  historical: "Historical",
  repealed: "Repealed",
  superseded: "Replaced by a later law",
};
// A judgment is decided, not in force or repealed, and nobody here follows what later courts did with
// it: its status says the one and its note the other (owner, 2026-11-18).
export const JUDGMENT_NOTE =
  "Published as delivered. A later appeal or overruling may not be recorded here.";
// The reviewers' own terms, where a record has them (Source.legal_status_detail).
export const LEGAL_STATUS_DETAIL: Record<string, string> = {
  in_force: "In force",
  partly_in_force: "Partly in force",
  not_yet_in_force: "Not yet in force",
  repealed: "Repealed",
  expired: "Expired",
  superseded: "Replaced by a later law",
  suspended: "Suspended",
  struck_down: "Struck down by a court",
  lapsed: "Lapsed",
  withdrawn: "Withdrawn",
  pending: "Bill, not yet passed",
  historical: "Historical",
  decided: "Decided",
};
export const statusLabel = (s: {
  document_type: string;
  legal_status: string;
  legal_status_detail?: string | null;
}) =>
  s.legal_status_detail && LEGAL_STATUS_DETAIL[s.legal_status_detail]
    ? LEGAL_STATUS_DETAIL[s.legal_status_detail]
    : s.document_type === "judgment" && s.legal_status === "unknown"
      ? "Decided"
      : (LEGAL_STATUS[s.legal_status] ?? s.legal_status);
export const RIGHTS_STATUS: Record<string, string> = {
  OPEN: "Open to reuse",
  OPEN_WITH_CONDITIONS: "Open to reuse, with conditions",
  LINK_ONLY: "Official link only",
  RESTRICTED: "Restricted",
  RIGHTS_UNDER_REVIEW: "Under review",
};
export function typeLabel(type: string): string {
  return DOCUMENT_TYPES[type] ?? type;
}

// The query's words, marked where they occur in a title.
export function Highlight({ text, query }: { text: string; query?: string }) {
  const words = (query ?? "")
    .split(/\s+/)
    .filter((w) => w.length > 1)
    .map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (!words.length) return <>{text}</>;
  const parts = text.split(new RegExp(`(${words.join("|")})`, "gi"));
  return (
    <>{parts.map((part, i) => (i % 2 ? <mark key={i}>{part}</mark> : part))}</>
  );
}

// One of a law's language versions, each its own page.
export type LanguageVersion = { language: string; id: string; title: string };

// Each language by its own name, as a reader of it would look for it.
export const LANGUAGE_NAMES: Record<string, string> = {
  rw: "Ikinyarwanda",
  en: "English",
  fr: "Français",
  sw: "Kiswahili",
  ar: "العربية",
  pt: "Português",
};

export type RightsRecord = {
  status: string;
  licence: string | null;
  legal_note: string;
  reviewer: string | null;
  reviewed_at: string | null;
  attribution_text: string | null;
  conditions: string[];
};

export const links = [
  ["/browse", "Explore the corpus"],
  ["/coverage", "Coverage"],
  ["/changes", "Changes"],
  ["/governance", "Rights & governance"],
  ["/developers", "Developers"],
  ["/pricing", "Pricing"],
];

export function SiteHeader({
  pathname,
  menu,
  onToggle,
}: {
  pathname: string;
  menu: boolean;
  onToggle: () => void;
}) {
  // Ask has its own sign-in action that preserves the pending question.
  const account = pathname === "/ask" ? "Console" : "Sign in";
  return (
    <header>
      <Link className="brand" to="/" aria-label="openalvary home">
        <BrandMark size={40} />
        <span>
          open<span className="brand-light">alvary</span>
        </span>
      </Link>
      <button
        className="mobile-toggle"
        aria-label="Toggle navigation"
        aria-expanded={menu}
        aria-controls="primary-navigation"
        onClick={onToggle}
      >
        {menu ? <X /> : <Menu />}
      </button>
      <nav
        id="primary-navigation"
        aria-label="Main navigation"
        className={menu ? "expanded" : ""}
      >
        {links.map(([url, label]) => (
          <Link
            key={url}
            to={url}
            // The documentation belongs to Developers.
            aria-current={
              pathname === url
                ? "page"
                : url === "/developers" && pathname.startsWith("/docs")
                  ? "true"
                  : undefined
            }
          >
            {label}
          </Link>
        ))}
        {/* On a phone, signing in moves into the menu; the Law check button stays beside it. */}
        <a className="nav-signin" href="/console">
          {account}
        </a>
      </nav>
      <div className="header-actions">
        <a className="header-signin" href="/console">
          {account}
        </a>
        <a className="button primary header-check" href="/agents/">
          Law check
        </a>
      </div>
    </header>
  );
}

export function ProjectRepository() {
  const project = useContext(ProjectContext);
  return project.repository_url ? (
    <a href={project.repository_url} target="_blank" rel="noreferrer">
      GitHub <ArrowUpRight size={14} />
    </a>
  ) : (
    <span>Repository publication pending</span>
  );
}

export function SiteFooter() {
  return (
    <footer>
      <Link className="footer-brand" to="/">
        <BrandMark size={28} />
        <span className="footer-brand-name">
          openalvary<span>Public legal infrastructure for Africa.</span>
        </span>
      </Link>
      <p>Public legal data. Clear provenance. Open possibilities.</p>
      <div className="footer-links">
        <Link to="/about">About & contribute</Link>
        <Link to="/pricing">Pricing</Link>
        <Link to="/connect">Connect AI tools</Link>
        <Link to="/docs">Docs</Link>
        <Link to="/releases">Releases</Link>
        <Link to="/privacy">Privacy</Link>
        <Link to="/terms">Terms</Link>
        <Link to="/security">Security</Link>
        <ProjectRepository />
      </div>
      <p className="footer-notice">
        OpenAlvary gives legal information, not legal advice. Copies can contain mistakes or be out of date. The
        official text prevails: check it before you rely on a record.
      </p>
    </footer>
  );
}

export function PageTitle({
  label,
  title,
  lang,
  children,
}: {
  label: string;
  title: string;
  lang?: string; // the title's language, when it is not the page's
  children: React.ReactNode;
}) {
  return (
    <div className="page-title">
      <div className="eyebrow">{label}</div>
      <h1 lang={lang}>{title}</h1>
      <p>{children}</p>
    </div>
  );
}

// One catalogue search result.
// One record in a catalogue list: its year, title, summary and kind, its status when one is known, and
// its official site. The title links to the record; the official site opens the source itself.
export function SourceRow({
  source: s,
  number,
  query,
  language,
  appearance,
}: {
  source: Source;
  number: number;
  query?: string; // words to mark in the title
  language?: string | null;
  appearance?: Publication | null; // on a series page: the issue of that series it was printed in
}) {
  const summary =
    s.summary && s.summary !== s.title && s.summary !== s.citation
      ? s.summary
      : null;
  const status = s.legal_status !== "unknown" ? statusLabel(s) : null;
  return (
    <article className="source-row" data-result={query ? number : undefined}>
      <span className="source-year">{s.year ?? ""}</span>
      <span className="source-info">
        <h3>
          <Link to={"/sources/" + s.id + (language && s.has_full_text ? "?lang=" + encodeURIComponent(language) : "")}>
            <Highlight text={s.title} query={query} />
          </Link>
        </h3>
        {summary ? <p>{summary}</p> : null}
        {appearance && publicationLine(appearance) ? (
          <p className="source-issue">{publicationLine(appearance)}</p>
        ) : null}
        <span className="source-kicker">
          {typeLabel(s.document_type)} <span aria-hidden="true">·</span>{" "}
          {jurisdictionName(s.jurisdiction_id)}
          {s.year ? (
            <span className="source-kicker-year">
              {" "}
              <span aria-hidden="true">·</span> {s.year}
            </span>
          ) : null}
          {s.has_full_text ? (
            <>
              {" "}
              <span aria-hidden="true">·</span> Full text
            </>
          ) : null}
        </span>
      </span>
      <span className="source-side">
        {status ? (
          <span className={"status-chip " + s.legal_status}>{status}</span>
        ) : null}
        <a
          className="source-host"
          href={s.canonical_url}
          target="_blank"
          rel="noreferrer"
        >
          {officialHost(s.canonical_url)}{" "}
          <ArrowUpRight size={14} aria-hidden="true" />
          <span className="visually-hidden">
            {" "}
            (official source of {s.title}, opens in a new tab)
          </span>
        </a>
      </span>
    </article>
  );
}

// The official site's name for a link: the domain of a government site, or "Official document"
// where the file sits on a storage service whose address means nothing to a reader.
export function officialHost(url: string): string {
  let host = "";
  try {
    host = new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return "Official source";
  }
  return /amazonaws\.com$|storage\.googleapis\.com$|blob\.core\.windows\.net$/.test(
    host,
  )
    ? "Official document"
    : host;
}

// The source's record and what readers may do with it, beside its text.
export function SourceRecord({
  source: s,
  rights,
  textLanguage,
  alone,
  brief,
}: {
  source: Source;
  rights?: RightsRecord;
  textLanguage?: string | null;
  alone?: boolean; // no document view beside it, whose status panel carries a judgment's note
  brief?: boolean; // the record page shows status, text and its rights note in their own sections
}) {
  const cleared = s.has_full_text;
  return (
    <>
      <div className="info-panel">
        <h2 className="panel-title">About this record</h2>
        <dl>
          <dt>Type</dt>
          <dd>{typeLabel(s.document_type)}</dd>
          {s.year ? (
            <>
              <dt>Year</dt>
              <dd>{s.year}</dd>
            </>
          ) : null}
          {s.authority_name ? (
            <>
              <dt>Issued by</dt>
              <dd>{s.authority_name}</dd>
            </>
          ) : null}
          <dt>Jurisdiction</dt>
          <dd>{s.jurisdiction_name || jurisdictionName(s.jurisdiction_id)}</dd>
          <dt>Record language</dt>
          <dd>
            {s.language_name ||
              (s.language && LANGUAGE_NAMES[s.language]) ||
              s.language}
          </dd>
          {textLanguage && (
            <>
              <dt>Text language</dt>
              <dd>{LANGUAGE_NAMES[textLanguage] ?? textLanguage}</dd>
            </>
          )}
          <dt>Citation</dt>
          <dd>{s.citation}</dd>
          <NumberRow source={s} />
          {s.publications?.length ? (
            <>
              <dt>Published in</dt>
              <dd>
                <ul className="published-in">
                  {s.publications.map((p, i) => (
                    <li key={i}>
                      <Link to={"/series/" + encodeURIComponent(p.series.id)}>{p.series.name}</Link>
                      {publicationLine(p) ? <>, {publicationLine(p)}</> : null}
                      {p.language ? ` (${LANGUAGE_NAMES[p.language] ?? p.language} edition)` : ""}
                      {p.url ? (
                        <>
                          {" · "}
                          <a href={p.url} target="_blank" rel="noreferrer">
                            Official copy
                          </a>
                        </>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </dd>
            </>
          ) : null}
          {brief ? null : (
            <>
              <dt>Status</dt>
              <dd>{statusLabel(s)}</dd>
              <dt>Text on this site</dt>
              <dd>
                {cleared
                  ? "Full text available"
                  : "Not yet: use the official source"}
              </dd>
            </>
          )}
          <dt>Reuse</dt>
          <dd>{RIGHTS_STATUS[s.rights_status] ?? s.rights_status}</dd>
          {rights?.licence ? (
            <>
              <dt>Licence</dt>
              <dd>{rights.licence}</dd>
            </>
          ) : null}
          {rights?.conditions.length ? (
            <>
              <dt>Conditions</dt>
              <dd>{rights.conditions.join("; ")}</dd>
            </>
          ) : null}
          {rights?.attribution_text ? (
            <>
              <dt>Attribution</dt>
              <dd>{rights.attribution_text}</dd>
            </>
          ) : null}
        </dl>
        {s.catalogue_note ? (
          <p className="record-note">{s.catalogue_note}</p>
        ) : null}
        {alone &&
        s.document_type === "judgment" &&
        s.legal_status === "unknown" ? (
          <p className="record-note">{JUDGMENT_NOTE}</p>
        ) : null}
      </div>
      {brief ? null : (
        <div className="notice">
          {cleared
            ? "This text may be reused on the terms above. Always cite the official source."
            : "This text has not been cleared for republishing yet. Being published officially does not, by itself, give permission to copy it."}
          <Link to="/governance">
            How we decide <ArrowRight size={15} aria-hidden="true" />
          </Link>
        </div>
      )}
    </>
  );
}
