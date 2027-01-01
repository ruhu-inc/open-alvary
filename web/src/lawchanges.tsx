// "Changes to this law" on the record page (legal-status plan, Phase 2B, 2026-12-07): what later laws did
// to the words of this law, as reviewers recorded them, and whether the text shown includes each. A law in
// force may have sections a later law substituted, repealed or amended: the text here is the law as
// published, so a reader is told which parts may not read as the law now does. The same rows the API and
// MCP serve (GET /site/v1/sources/{id}/legal-changes).
import { Fragment, useMemo, useState } from "react";
import { anchorForLocator, type TextVersion } from "./published-text";
import type { Source } from "./site";

export type ChangeInText = {
  version_id: string;
  language: string;
  content_hash: string;
  in_this_text: "yes" | "no" | "partly" | "unknown";
};
export type LegalChange = {
  event_id: string;
  effect: "substituted" | "inserted" | "repealed" | "words_amended" | "renumbered";
  affected: string;
  affected_locators?: string[];
  inserted?: string[] | null;
  insert_after?: string | null;
  amending_citation?: string | null;
  amending_provision?: string | null;
  effective_from?: string | null;
  precision: "day" | "month" | "year" | "unknown";
  conditions?: string | null;
  texts: ChangeInText[];
  evidence_url?: string | null;
  note?: string | null;
  amending_words?: string | null;
  // "on_words_put_in": another law changed, in words this record had put there. Its own text did not.
  relation?: "direct" | "on_words_put_in";
  amended_law?: string | null;
  amended_work_id?: string | null;
  put_in_by_provision?: string | null;
  put_in_by_locator?: string | null;
  superseded_by?: string | null;
};
type Edition = Pick<TextVersion, "id" | "language" | "content_hash">;
type EditionKey = Omit<ChangeInText, "in_this_text">;
export type LegalChangePage = {
  source_id: string;
  total: number;
  total_direct?: number;
  items: LegalChange[];
  // Every current change counted once by what an edition includes, those past the first hundred too.
  version_summaries?: (EditionKey & Counts & Bounded)[];
  // By language, only while coverage statements are switched on (Q04-T5).
  coverage?: Record<string, Coverage>;
};
type Bounded = {
  // When the changes this text does not include, or may not, take effect.
  timing?: Record<"in_effect" | "prospective" | "uncertain", number>;
  assessed_on?: string | null;
  // Those of them past the first hundred: how many, and the laws that made them (AR06).
  unlisted?: { total: number; laws: { amending_citation: string; count: number; evidence_url: string | null }[] };
};
export type Coverage = {
  state: "complete" | "incomplete" | "unknown";
  since?: string | null;
  cutoff?: string;
  exclusions?: string[];
  statement?: string | null;
};
type Counts = Record<"included" | "omitted" | "partial" | "unchecked", number>;

const EFFECT: Record<LegalChange["effect"], string> = {
  substituted: "Substituted",
  inserted: "Inserted",
  repealed: "Repealed",
  words_amended: "Words amended",
  renumbered: "Renumbered",
};
const IN_TEXT: Record<ChangeInText["in_this_text"], string> = {
  yes: "Included",
  no: "Not included",
  partly: "Partly included",
  unknown: "Not checked",
};
const SHOWN = 10;

function when(c: LegalChange): string {
  if (!c.effective_from || c.precision === "unknown") return c.conditions ? `When: ${c.conditions}` : "Date not certain";
  const d = new Date(c.effective_from + "T00:00:00Z");
  const opts: Intl.DateTimeFormatOptions =
    c.precision === "year"
      ? { year: "numeric", timeZone: "UTC" }
      : c.precision === "month"
        ? { month: "long", year: "numeric", timeZone: "UTC" }
        : { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" };
  return "From " + d.toLocaleDateString("en-GB", opts);
}

function selected<T extends EditionKey>(rows: T[], version?: Edition): T | undefined {
  if (!version?.language) return undefined;
  const matches = rows.filter((t) =>
    t.version_id === version.id && t.language === version.language && t.content_hash === version.content_hash
  );
  return matches.length === 1 ? matches[0] : undefined;
}

function answer(c: LegalChange, version?: Edition): ChangeInText["in_this_text"] {
  return selected(c.texts, version)?.in_this_text ?? "unknown";
}

const away = (c: LegalChange) => c.relation === "on_words_put_in";
const live = (page?: LegalChangePage) => (page?.items ?? []).filter((c) => !c.superseded_by && !away(c));
/** The later changes to words this record put into another law: kept apart, for its own text stands. */
const putIn = (page?: LegalChangePage) => (page?.items ?? []).filter((c) => !c.superseded_by && away(c));
/** How many changes to the record's own words there are, and how many of them the page lists. */
const own = (page: LegalChangePage) => page.total_direct ?? page.total;
const ownListed = (page: LegalChangePage) => page.items.filter((c) => !away(c)).length;

/** "2 not included, 1 included in part and 3 not checked", or "" when there are none. */
function gaps(counts: Counts) {
  const parts = [
    counts.omitted ? `${counts.omitted} not included` : "",
    counts.partial ? `${counts.partial} included in part` : "",
    counts.unchecked ? `${counts.unchecked} not checked` : "",
  ].filter(Boolean);
  return parts.length > 1 ? parts.slice(0, -1).join(", ") + " and " + parts[parts.length - 1] : (parts[0] ?? "");
}

function counted(items: LegalChange[], version: Edition): Counts {
  const counts: Counts = { included: 0, omitted: 0, partial: 0, unchecked: 0 };
  const name = { yes: "included", no: "omitted", partly: "partial", unknown: "unchecked" } as const;
  for (const c of items) counts[name[answer(c, version)]] += 1;
  return counts;
}

const day = (value: string) =>
  new Date(value + "T00:00:00Z").toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });

/** When the missing changes take effect, where that is not simply "now". */
function timed(timing: Bounded["timing"]) {
  if (!timing) return "";
  const parts = [
    timing.in_effect && (timing.prospective || timing.uncertain) ? `${timing.in_effect} in effect` : "",
    timing.prospective ? `${timing.prospective} not yet in effect` : "",
    timing.uncertain ? `${timing.uncertain} with no certain date` : "",
  ].filter(Boolean);
  return parts.length ? ` Of these: ${parts.join(", ")}.` : "";
}

/** The missing changes a page has no room to list, by the laws that made them, with the official source. */
function Unlisted({ found }: { found: Bounded["unlisted"] }) {
  if (!found?.total) return null;
  const named = found.laws.reduce((sum, law) => sum + law.count, 0);
  return (
    <>
      {" "}
      {found.total} of them {found.total === 1 ? "is" : "are"} not in the list on this page
      {found.laws.length ? ", made by " : ""}
      {found.laws.map((law, i) => (
        <span key={law.amending_citation}>
          {i ? ", " : ""}
          {law.evidence_url ? <a href={law.evidence_url} target="_blank" rel="noreferrer">{law.amending_citation}</a> : law.amending_citation}
          {found.total > 1 ? ` (${law.count})` : ""}
        </span>
      ))}
      {found.laws.length && named < found.total ? " and other laws" : ""}.
    </>
  );
}

/** What was checked for changes, in the reviewed scope only (Q04-T5). Nothing here says a law was never changed. */
export function CoverageLine({ coverage }: { coverage?: Coverage }) {
  if (!coverage) return null;
  if (coverage.state === "unknown" || !coverage.cutoff)
    return <p className="law-changes-coverage">Whether every later change has been recorded has not been checked.</p>;
  const period = `${coverage.since ? `from ${day(coverage.since)} ` : ""}up to ${day(coverage.cutoff)}`;
  return (
    <div className="law-changes-coverage">
      <p>
        {coverage.state === "incomplete"
          ? `Change coverage is incomplete: later changes were checked only in part, ${period}.`
          : `${coverage.statement ? coverage.statement + "." : "Later changes were checked."} Checked ${period}.`}
      </p>
      {coverage.exclusions?.length ? (
        <>
          <p>Not checked:</p>
          <ul>{coverage.exclusions.map((text) => <li key={text}>{text}</li>)}</ul>
        </>
      ) : null}
    </div>
  );
}

/** Above the text: how many later changes it does not include, or may not. */
export function ChangesBanner({
  source,
  changes,
  version,
}: {
  source: Source;
  changes?: LegalChangePage;
  version: Edition;
}) {
  if (!source.changes_summary) return null;
  // The counts arrive after the text, and change with the edition: the place they go is announced.
  return (
    <div role="status">
      <Missing changes={changes} version={version} />
    </div>
  );
}

function Missing({ changes, version }: { changes?: LegalChangePage; version: Edition }) {
  const items = live(changes);
  const complete = changes && ownListed(changes) === own(changes);
  // The server's count covers every current change; the list alone does only when it is whole.
  const summary = selected(changes?.version_summaries ?? [], version);
  const counts =
    summary ?? (complete ? counted(items, version) : undefined);
  if (!counts) {
    return (
      <p className="changes-banner" role="note">
        <strong>As published.</strong> We cannot confirm whether this edition includes all recorded changes.
      </p>
    );
  }
  const missing = counts.omitted + counts.partial + counts.unchecked;
  if (!missing) return null;
  return (
    <p className="changes-banner" role="note">
      <strong>As published.</strong> {missing} later change{missing === 1 ? "" : "s"} to this law{" "}
      {missing === 1 ? "is" : "are"} not shown in this text, or may not be ({gaps(counts)}). The parts concerned
      may not read as the law now does: see <a href="#law-changes">Changes to this law</a>.
      {timed(summary?.timing)}
      <Unlisted found={summary?.unlisted} />
    </p>
  );
}

/** The table: grouped by the law that makes each change, filtered by part, folded past ten rows. */
export function LawChanges({ changes, version }: { changes: LegalChangePage; version?: Edition }) {
  const [filter, setFilter] = useState("");
  const [all, setAll] = useState(false);
  const items = live(changes);
  const shown = useMemo(() => {
    const q = filter.trim().toLowerCase();
    return q ? items.filter((c) => [c.affected, ...(c.inserted ?? [])].join(" ").toLowerCase().includes(q)) : items;
  }, [items, filter]);
  const visible = all ? shown : shown.slice(0, SHOWN);
  // A warning's cause may lie past the first hundred (AR06): say so beside the list, and where it is.
  const unlisted = own(changes) - ownListed(changes);
  const counts = version && selected(changes.version_summaries ?? [], version);
  const listed = version && counted(items, version);
  const hidden =
    counts && listed
      ? counts.omitted + counts.partial + counts.unchecked - listed.omitted - listed.partial - listed.unchecked
      : 0;
  const groups: [string, LegalChange[]][] = [];
  for (const c of visible) {
    const by = c.amending_citation || "Law not named";
    const group = groups.find(([name]) => name === by);
    if (group) group[1].push(c);
    else groups.push([by, [c]]);
  }
  return (
    <section className="law-changes" id="law-changes" aria-labelledby="law-changes-h">
      <h2 id="law-changes-h">Changes to this law</h2>
      <p className="law-changes-intro">
        What later laws did to this law, as reviewers recorded it. A repealed part may no longer be in force, and
        the words of any other changed part may not be current here. None listed for a part doesn't mean it was
        never amended.
        {counts?.assessed_on ? ` Last reviewed on ${day(counts.assessed_on)}.` : ""}
      </p>
      <CoverageLine coverage={version?.language ? changes.coverage?.[version.language] : undefined} />
      {items.length > SHOWN ? (
        <label className="law-changes-filter">
          Section{" "}
          <input
            type="search"
            value={filter}
            placeholder="s. 5"
            onChange={(e) => setFilter(e.target.value)}
          />
        </label>
      ) : null}
      <table className="law-changes-table">
        <thead>
          <tr>
            <th scope="col">Part</th>
            <th scope="col">Change</th>
            <th scope="col">When</th>
            <th scope="col">In this text</th>
          </tr>
        </thead>
        {groups.map(([by, rows]) => (
          <tbody key={by}>
            <tr className="law-changes-group">
              <th scope="rowgroup" colSpan={4}>
                {by}
              </th>
            </tr>
            {rows.map((c) => (
              <Fragment key={c.event_id}>
              <tr className={c.amending_words ? "law-changes-worded" : undefined}>
                <td>
                  {c.effect === "inserted"
                    ? `${(c.inserted ?? []).join(", ")} (after ${c.affected})`
                    : c.affected === "whole"
                      ? "The whole law"
                      : c.affected}
                </td>
                <td>
                  {EFFECT[c.effect]}
                  {c.amending_provision ? ` by ${c.amending_provision}` : ""}
                  {c.evidence_url ? (
                    <>
                      {" · "}
                      <a href={c.evidence_url} target="_blank" rel="noreferrer">
                        source
                      </a>
                    </>
                  ) : null}
                </td>
                <td>{when(c)}</td>
                <td>{IN_TEXT[answer(c, version)]}</td>
              </tr>
              {c.amending_words ? (
                <tr className="law-changes-words">
                  <td colSpan={4}>
                    <details>
                      <summary>
                        Read the amending words
                        <span className="visually-hidden"> for {c.effect === "inserted" ? (c.inserted ?? []).join(", ") : c.affected}</span>
                      </summary>
                      <blockquote>{c.amending_words}</blockquote>
                    </details>
                  </td>
                </tr>
              ) : null}
              </Fragment>
            ))}
          </tbody>
        ))}
      </table>
      {shown.length > SHOWN && !all ? (
        <button type="button" className="link-button" onClick={() => setAll(true)}>
          Show all {shown.length}
        </button>
      ) : null}
      {unlisted > 0 ? (
        <p className="law-changes-more">
          This page lists the newest {ownListed(changes)}. {unlisted} more {unlisted === 1 ? "is" : "are"} recorded
          {hidden > 0
            ? `, and ${hidden === 1 ? "one of them is a change" : `${hidden} of them are changes`} this text does not include or may not`
            : ""}
          .<Unlisted found={counts?.unlisted} /> The API lists every one: <a href="/docs/api/get-legal-changes">Get a record's changes</a>.
        </p>
      ) : null}
    </section>
  );
}

/** Above the text of an Act that put words into another law, where a later Act changed them there. */
export function PutInBanner({ source, changes }: { source: Source; changes?: LegalChangePage }) {
  if (!putIn(changes).length) return null;
  return (
    <p className="changes-banner" role="note">
      <strong>As published{source.year ? ` in ${source.year}` : ""}.</strong> A later law changed some of the
      words this Act put into {laws(putIn(changes)).length > 1 ? "other laws" : "the main law"}. See{" "}
      <a href="#later-changes">Later changes</a>.
    </p>
  );
}

const laws = (items: LegalChange[]) => [...new Map(items.map((c) => [c.amended_law ?? "", c])).values()];

const LATER: Record<LegalChange["effect"], string> = {
  substituted: "Replaced",
  inserted: "Inserted",
  repealed: "Repealed",
  words_amended: "Words amended",
  renumbered: "Renumbered",
};

/** "s. 39A(2a)" as the sentence names it: "New subsection (2a)", else "New s. 39C". */
function fresh(c: LegalChange) {
  const names = c.inserted ?? [];
  const parts = names.map((n) => (n.startsWith(c.affected + "(") ? n.slice(c.affected.length) : ""));
  return names.length && parts.every((p) => /^\([^()]+\)$/.test(p))
    ? `New ${parts.length > 1 ? "subsections" : "subsection"} ${parts.join(", ")}`
    : `New ${names.join(", ")}`;
}

/** What later laws did, in another law, to the words this Act put there. Never said of this Act's text. */
export function LaterChanges({ changes }: { changes: LegalChangePage }) {
  const [all, setAll] = useState(false);
  const items = putIn(changes);
  if (!items.length) return null;
  const amended = laws(items);
  const one = amended.length === 1;
  const main = one ? "the main law" : "other laws";
  const groups: [string, LegalChange[]][] = [];
  for (const c of all ? items : items.slice(0, SHOWN)) {
    const day = when(c);
    const by = `${c.amending_citation || "Law not named"}, ${day[0].toLowerCase()}${day.slice(1)}`;
    const group = groups.find(([name]) => name === by);
    if (group) group[1].push(c);
    else groups.push([by, [c]]);
  }
  return (
    <section className="law-changes later-changes" id="later-changes" aria-labelledby="later-changes-h">
      <h2 id="later-changes-h">Later changes to words this Act put into {main}</h2>
      <p className="law-changes-intro">
        These changes were made to {main}, not to this Act. This Act's own text stays as published.
      </p>
      <table className="law-changes-table">
        <thead>
          <tr>
            <th scope="col">{one ? "In the main law" : "In the other law"}</th>
            <th scope="col">Put there by this Act</th>
            <th scope="col">What happened</th>
          </tr>
        </thead>
        {groups.map(([by, rows]) => (
          <tbody key={by}>
            <tr className="law-changes-group">
              <th scope="rowgroup" colSpan={3}>{by}</th>
            </tr>
            {rows.map((c) => (
              <Fragment key={c.event_id}>
                <tr className={c.amending_words ? "law-changes-worded" : undefined}>
                  <td data-label={one ? "In the main law" : "In the other law"}>
                    {c.affected === "whole" ? "The whole law" : c.affected}
                    {one ? "" : ` of the ${c.amended_law ?? "other law"}`}
                  </td>
                  <td data-label="Put there by this Act">
                    {c.put_in_by_locator ? (
                      <a href={"#" + anchorForLocator(c.put_in_by_locator.split("__")[0])}>{c.put_in_by_provision}</a>
                    ) : (
                      c.put_in_by_provision
                    )}
                  </td>
                  <td data-label="What happened">
                    {c.effect === "inserted" ? `${fresh(c)} inserted` : LATER[c.effect]}
                    {c.amending_provision ? ` by ${c.amending_provision}` : ""}
                    {c.evidence_url ? (
                      <>
                        {" · "}
                        <a href={c.evidence_url} target="_blank" rel="noreferrer">
                          source<span className="visually-hidden"> for {c.affected}</span>
                        </a>
                      </>
                    ) : null}
                  </td>
                </tr>
                {c.amending_words ? (
                  <tr className="law-changes-words">
                    <td colSpan={3}>
                      <details>
                        <summary>
                          Read the {c.effect === "inserted" || c.effect === "substituted" ? "new" : "amending"} words
                          <span className="visually-hidden">
                            {" "}for {c.effect === "inserted" ? (c.inserted ?? []).join(", ") : c.affected}
                          </span>
                        </summary>
                        <blockquote>{c.amending_words}</blockquote>
                      </details>
                    </td>
                  </tr>
                ) : null}
              </Fragment>
            ))}
          </tbody>
        ))}
      </table>
      {items.length > SHOWN && !all ? (
        <button type="button" className="link-button" onClick={() => setAll(true)}>
          Show all {items.length}
        </button>
      ) : null}
      {amended.map((c) => (
        <p className="law-changes-more" key={c.amended_law ?? ""}>
          {one ? "The main law, the " : "The "}
          {c.amended_work_id ? (
            <><a href={"/sources/" + encodeURIComponent(c.amended_work_id)}>{bare(c.amended_law)}</a>, is in OpenAlvary.</>
          ) : (
            <>{bare(c.amended_law)}, is not yet in OpenAlvary.</>
          )}
        </p>
      ))}
    </section>
  );
}

const bare = (name?: string | null) => (name ?? "law changed").replace(/^The /, "");

/** The sections of this Act whose words in the main law were changed later: a marker of its own, for the
 * section itself did not change. */
export function laterMarks(changes: LegalChangePage | undefined): Map<string, string[]> {
  const marks = new Map<string, string[]>();
  for (const c of putIn(changes)) {
    if (!c.put_in_by_locator) continue;
    const id = anchorForLocator(c.put_in_by_locator.split("__")[0]);
    const what = c.effect === "inserted" ? `${fresh(c)} inserted` : LATER[c.effect].toLowerCase();
    marks.set(id, [...(marks.get(id) ?? []), `${c.affected}: ${what} by ${c.amending_citation ?? "a later law"}`]);
  }
  return marks;
}

/** For the reader's markers: each changed provision's block id (its section or article: the first part of
 * its locator), with the sentences to show, for the changes this text does not include or may not. An
 * insertion marks the provision it follows. A change to a part inside the block (s. 5(2)) names that part
 * as cited, so the marker on s. 5 never reads as a change to the whole section. */
export function changeMarks(changes: LegalChangePage | undefined, version: Edition | undefined): Map<string, string[]> {
  const marks = new Map<string, string[]>();
  for (const c of live(changes)) {
    if (answer(c, version) === "yes") continue;
    const targets = c.effect === "inserted" ? [c.insert_after ?? ""] : c.affected_locators ?? [];
    const by = c.amending_citation ?? "a later law";
    for (const locator of new Set(targets.filter(Boolean).map((l) => l.split("__")[0]))) {
      const inside = targets.some((l) => l.startsWith(locator + "__"));
      const said =
        c.effect === "inserted"
          ? `${(c.inserted ?? []).join(", ")} inserted after ${inside ? c.affected : "it"} by ${by}`
          : inside
            ? `${c.affected}: ${EFFECT[c.effect].toLowerCase()} by ${by}`
            : `${EFFECT[c.effect]} by ${by}`;
      const id = anchorForLocator(locator);
      marks.set(id, [...(marks.get(id) ?? []), said]);
    }
  }
  return marks;
}
