// A record's place in the law, beside the record: whether it is current and, when it has been
// repealed or replaced, the law in force in its place now; the records it repeals, amends, commences,
// gives effect to or is made under; those that repealed, amended, commenced or gave effect to it; what
// it cites and is cited by, a judgment's by paragraph; and the instruments made under it. How judgments
// treat one another is told passage by passage, in its own section (caselaw.tsx). Only links between public
// records that a reviewer has checked against the official text (GET /site/v1/sources/{id}/relationships).
import { ArrowRight, ExternalLink } from "lucide-react";
import { anchorForLocator } from "./published-text";
import { LEGAL_STATUS, Link, statusLabel } from "./site";

export type Related = {
  kind: string;
  source_id: string;
  title: string;
  citation: string;
  legal_status: string;
  year?: number | null;
  effective_date?: string | null;
  evidence_url: string;
  verified: boolean;
  // A judgment's reviewed citation: the citing paragraph and the part it cites, and its review.
  assertion_id?: string;
  citing_locator?: string;
  citing_pinpoint?: string;
  cited_locator?: string;
  cited_pinpoint?: string;
  review?: { reviewed_at?: string };
  // The reviewed changes to a law's words that this link restates (GRF-11): how many, whether one reaches
  // the whole law, the parts they reach, and whether two give different dates. Absent: the link is
  // between the records as wholes and says nothing of any provision.
  effects?: {
    changes: number;
    whole: boolean;
    parts: string[];
    dates_differ: boolean;
  };
};
export type History = {
  source_id: string;
  legal_status: string;
  current: { source_id: string; title: string; citation: string } | null;
  total: number;
  items: Related[];
  enables: Related[];
  enables_total: number;
  // Where each list continues (M9d-1): read by LinkedRecords through the route, never kept.
  next_cursor?: string | null;
  enables_next_cursor?: string | null;
};

// How the other record relates to this one, in the order a reader asks: what replaced it first.
export const KINDS: [string, string][] = [
  ["repealed_by", "Repealed by"],
  ["superseded_by", "Replaced by"],
  ["amended_by", "Amended by"],
  ["commenced_by", "Brought into force by"],
  ["made_under", "Made under"],
  ["transposes", "Transposes"],
  ["domesticates", "Domesticates"],
  ["implements", "Implements"],
  ["ratifies", "Ratifies"],
  ["repeals", "Repeals"],
  ["supersedes", "Replaces"],
  ["amends", "Amends"],
  ["commences", "Brings into force"],
  ["transposed_by", "Transposed by"],
  ["domesticated_by", "Domesticated by"],
  ["implemented_by", "Implemented by"],
  ["ratified_by", "Ratified by"],
  ["cross_reference", "See also"],
  ["cites", "Cites"],
  ["cited_by", "Cited by"],
];

const record = (id: string) => "/sources/" + encodeURIComponent(id);

export function day(value: string) {
  return new Date(value + "T00:00:00Z").toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

// What a link's reviewed changes reach, in words: "3 reviewed changes to 2 parts".
export function reach(item: Related) {
  const e = item.effects;
  if (!e) return "";
  const n = `${e.changes} reviewed change${e.changes === 1 ? "" : "s"}`;
  const to = e.whole
    ? "the whole law"
    : `${e.parts.length} part${e.parts.length === 1 ? "" : "s"}`;
  return `${n} to ${to}${e.dates_differ ? ", with differing dates recorded" : ""}`;
}

/** A passage as a link to it: on this page, or on the other record's (`of`). Plain words where the part
 * has no address. */
export function Passage({ of, locator, said }: { of?: string; locator?: string | null; said: string }) {
  if (!locator) return <>{said}</>;
  const at = "#" + anchorForLocator(locator);
  return of ? <Link to={record(of) + at}>{said}</Link> : <a href={at}>{said}</a>;
}

// Where a judgment's citation is: its paragraph and the part it cites, each a link to the words.
export function Where({ item }: { item: Related }) {
  if (!item.citing_pinpoint) return null;
  const here = item.kind === "cites";
  return (
    <>
      <Passage
        of={here ? undefined : item.source_id}
        locator={item.citing_locator}
        said={`paragraph ${item.citing_pinpoint}`}
      />
      {item.cited_pinpoint ? (
        <>
          , on{" "}
          <Passage of={here ? item.source_id : undefined} locator={item.cited_locator} said={item.cited_pinpoint} />
        </>
      ) : null}
    </>
  );
}

function Item({ item }: { item: Related }) {
  return (
    <li>
      <Link to={record(item.source_id)}>{item.title}</Link>
      <span className="history-meta">
        {item.citing_pinpoint ? " · " : ""}
        <Where item={item} />
        {item.effective_date ? ` · from ${day(item.effective_date)}` : ""}
        {item.kind !== "repealed_by" && item.kind !== "superseded_by" && item.legal_status !== "unknown"
          ? ` · ${LEGAL_STATUS[item.legal_status] ?? item.legal_status}`
          : ""}
        {" · "}
        <a href={item.evidence_url} target="_blank" rel="noreferrer">
          official text <ExternalLink size={12} aria-hidden="true" />
        </a>
      </span>
    </li>
  );
}

// Under the title of a repealed or replaced record: the law to read instead.
export function CurrentLaw({ history }: { history?: History }) {
  if (!history?.current) return null;
  const replaced =
    history.legal_status === "superseded" ? "Replaced" : "Repealed";
  return (
    <div className="current-law" role="note">
      <strong>{replaced}.</strong> The law in force in its place now:{" "}
      <Link to={record(history.current.source_id)}>
        {history.current.title} <ArrowRight size={14} aria-hidden="true" />
      </Link>
    </div>
  );
}

export function RecordHistory({
  history,
  source,
}: {
  history?: History;
  source: { document_type: string }; // a judgment is decided, where a law's status is not yet confirmed
}) {
  if (!history) return null;
  const groups = KINDS.map(
    ([kind, label]) =>
      [label, history.items.filter((r) => r.kind === kind)] as const,
  ).filter(([, items]) => items.length);
  const more = history.enables_total - history.enables.length;
  return (
    <section
      className="info-panel record-history"
      aria-labelledby="record-history"
    >
      <h3 id="record-history">History</h3>
      <p>
        {statusLabel({
          document_type: source.document_type,
          legal_status: history.legal_status,
        })}
        {history.current ? (
          <>
            . In force in its place now:{" "}
            <Link to={record(history.current.source_id)}>
              {history.current.title}
            </Link>
          </>
        ) : null}
        .
      </p>
      {groups.map(([label, items]) => (
        <div key={label}>
          <h4>{label}</h4>
          <ul>
            {items.map((item) => (
              <Item
                key={item.assertion_id ?? item.kind + item.source_id}
                item={item}
              />
            ))}
          </ul>
        </div>
      ))}
      {history.total > history.items.length ? (
        <p>and {history.total - history.items.length} more</p>
      ) : null}
      {history.enables_total ? (
        <details>
          <summary>
            {history.enables_total} instrument
            {history.enables_total === 1 ? " is" : "s are"} made under it
          </summary>
          <ul>
            {history.enables.map((item) => (
              <Item key={item.source_id} item={item} />
            ))}
          </ul>
          {more > 0 ? <p>and {more} more</p> : null}
        </details>
      ) : null}
      {!groups.length && !history.enables_total ? (
        <p className="history-none">No checked links to other records yet.</p>
      ) : null}
    </section>
  );
}
