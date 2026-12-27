// A judgment's page: what its opinions decided, passage by passage (reviewed propositions), and how it
// and other public judgments treat one another (reviewed findings on a citation). Both are narrow on
// purpose: one passage, one opinion, one issue. Nothing here says a judgment is good law or bad law as
// a whole. Read from the website's own route (GET /site/v1/sources/{id}/case-law), a page of citations
// at a time; what weight a passage has in one court is asked of GET /site/v1/propositions/{id}.
//
// Nothing read here is kept: not in the address, in storage or in the counts the site keeps.
import { useEffect, useId, useRef, useState } from "react";
import { Passage, day } from "./history";
import { Link } from "./site";

type Proposition = {
  proposition_id: string;
  state: "reviewed" | "unassessed";
  locator?: string;
  pinpoint?: string;
  quote?: string;
  opinion?: string;
  role?: "holding" | "obiter" | "other";
  issue?: string;
};
type Finding = {
  id: string;
  opinion: string;
  issue: string;
  citing_locator: string;
  cited_locator?: string | null;
  forum?: string | null;
  matter?: string | null;
  assessed_on: string;
  treatment?: string;
  outcome?: string;
  order_scope?: string;
  state?: "contested" | "unassessed";
};
type CitationFindings = {
  citation_id: string;
  kind: "cites" | "cited_by";
  source_id: string;
  title: string;
  treatments: Finding[];
  procedure: Finding[];
  unresolved: Finding[];
};
type Named = Record<string, string | null>;
type Citations = {
  source_id: string;
  findings: CitationFindings[];
  next_cursor: string | null;
  courts: Named;
  matters: Named;
};
type Forum = {
  jurisdiction: string;
  jurisdiction_name: string | null;
  courts: { id: string; name: string }[];
  matters: { id: string; name: string }[];
};
export type CaseLaw = Citations & {
  propositions: Proposition[];
  forums: Forum[];
};
type Weight = {
  state: "reviewed" | "unassessed";
  deciding_court: string | null;
  forum: string | null;
  relation: string;
  applies: string;
  on: string;
};

const ROLE: Record<string, string> = {
  holding: "Holding",
  obiter: "Said in passing",
  other: "Other passage",
};
const OPINION: Record<string, string> = {
  majority: "the majority",
  concurrence: "a concurring opinion",
  dissent: "a dissenting opinion",
  plurality: "a plurality",
  order: "the order",
  unknown: "an opinion",
};
// How the decisions of the court that decided bear on the court asked about, by the reviewed register.
const RELATION: Record<string, (from: string, on: string) => string> = {
  binding: (from, on) => `Decisions of ${from} bind ${on}.`,
  persuasive: (from, on) => `Decisions of ${from} may persuade ${on}, and do not bind it.`,
  prevails_on_matter: (from, on) =>
    `On this subject matter, decisions of ${from} take precedence over those of ${on}.`,
  binding_in_referred_case: (from, on) =>
    `A ruling of ${from} binds ${on} only in a case that ${on} referred to it.`,
  not_applicable: (from, on) => `${from} and ${on} are in separate systems of courts.`,
};
const APPLIES: Record<string, string> = {
  binding: "Reviewers have assessed this passage as binding there.",
  persuasive: "Reviewers have assessed this passage as persuasive there, not binding.",
  not_binding: "Reviewers have assessed this passage as not binding there.",
  unresolved: "Reviewers have not agreed what weight this passage has there.",
  unassessed: "Not assessed: what weight this passage itself has there has not been reviewed.",
};

// A paragraph as a reader cites it: "para_12" is [12]; a later opinion's keeps its opinion number.
export function paragraphOf(locator?: string | null) {
  if (!locator) return "";
  const parts = locator.split("__").map((part) => {
    const [kind, number] = part.split("_");
    return kind === "para" && number
      ? `[${number}]`
      : kind === "op" && number
        ? `op. ${number}`
        : part;
  });
  return parts.join(" ");
}

const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
const record = (id: string) => "/sources/" + encodeURIComponent(id);

const Para = ({ of, locator, label }: { of?: string; locator?: string | null; label?: string }) => (
  <Passage of={of} locator={locator} said={locator ? `paragraph ${label ?? paragraphOf(locator)}` : "a passage"} />
);

function limit(f: Finding, names: Pick<Citations, "courts" | "matters">) {
  const parts = [
    f.forum ? (names.courts[f.forum] ?? "one court, which our court register does not name") : "",
    f.matter ? (names.matters[f.matter] ?? "one subject matter") : "",
  ].filter(Boolean);
  return parts.length ? ` Limited to ${parts.join(", on ")}.` : "";
}

function Findings({ item, names }: { item: CitationFindings; names: Pick<Citations, "courts" | "matters"> }) {
  // Which judgment speaks: the citing one. On the cited judgment's page that is the other record.
  const here = item.kind === "cites";
  const citing = here ? "this judgment" : item.title;
  const cited = here ? item.title : "this judgment";
  const speaks = (f: Finding) => <Para of={here ? undefined : item.source_id} locator={f.citing_locator} />;
  const assessed = (f: Finding) => <span className="history-meta"> Assessed {day(f.assessed_on)}.</span>;
  return (
    <li>
      <p className="caselaw-pair">
        {here ? "Cites " : "Cited by "}
        <Link to={record(item.source_id)}>{item.title}</Link>
      </p>
      <ul>
        {item.treatments.map((f) => (
          <li key={f.id}>
            {capital(OPINION[f.opinion] ?? "an opinion")} of {citing}, at {speaks(f)},{" "}
            <strong>{f.treatment}</strong>{" "}
            <Para of={here ? item.source_id : undefined} locator={f.cited_locator} /> of {cited} on {f.issue}.
            {limit(f, names)}
            {assessed(f)}
          </li>
        ))}
        {item.procedure.map((f) => (
          <li key={f.id}>
            The order was <strong>{f.outcome}</strong> ({f.order_scope}), at {speaks(f)} of {citing}. This is what
            happened to the order, not a view of the law.
            {assessed(f)}
          </li>
        ))}
        {item.unresolved.map((f) => (
          <li key={f.id} className="muted">
            On {f.issue}, at {speaks(f)} of {citing}:{" "}
            {f.state === "contested"
              ? "reviewers disagree, so no conclusion is given."
              : "being assessed again, so no conclusion is given."}
            {assessed(f)}
          </li>
        ))}
      </ul>
    </li>
  );
}

const assessed = (item: CitationFindings) =>
  item.treatments.length + item.procedure.length + item.unresolved.length > 0;

/** What weight a passage has in the court a reader chooses: asked only when they do. */
function InMyCourt({ proposition, forums }: { proposition: Proposition; forums: Forum[] }) {
  const id = useId();
  const [court, setCourt] = useState(""); // "ng ng-ca": the register, then the court
  const [matter, setMatter] = useState("");
  const [weight, setWeight] = useState<Weight | "loading" | "failed" | null>(null);
  const [place, forum] = court.split(" ");
  const matters = forums.find((f) => f.jurisdiction === place)?.matters ?? [];
  useEffect(() => {
    if (!forum) return setWeight(null);
    const controller = new AbortController();
    setWeight("loading");
    const query = new URLSearchParams({ forum, forum_jurisdiction: place });
    if (matter) query.set("matter", matter);
    fetch(`/site/v1/propositions/${proposition.proposition_id}?${query}`, { signal: controller.signal })
      .then((answer) => {
        if (!answer.ok) throw new Error(String(answer.status));
        return answer.json();
      })
      .then(setWeight)
      .catch((error) => {
        if (error.name !== "AbortError") setWeight("failed");
      });
    return () => controller.abort();
  }, [proposition.proposition_id, place, forum, matter]);
  const from = (typeof weight === "object" && weight?.deciding_court) || "the court that decided it";
  const on = (typeof weight === "object" && weight?.forum) || "that court";
  return (
    <details className="caselaw-weight">
      <summary>What weight does it have in a court?</summary>
      <div className="caselaw-ask">
        <label htmlFor={id + "c"}>Court</label>
        <select id={id + "c"} value={court} onChange={(e) => setCourt(e.target.value)}>
          <option value="">Choose a court</option>
          {forums.map((f) => (
            <optgroup key={f.jurisdiction} label={f.jurisdiction_name ?? f.jurisdiction.toUpperCase()}>
              {f.courts.map((c) => (
                <option key={c.id} value={`${f.jurisdiction} ${c.id}`}>
                  {c.name}
                </option>
              ))}
            </optgroup>
          ))}
        </select>
        {matters.length ? (
          <>
            <label htmlFor={id + "m"}>Subject matter</label>
            <select id={id + "m"} value={matter} onChange={(e) => setMatter(e.target.value)}>
              <option value="">Any or not known</option>
              {matters.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name}
                </option>
              ))}
            </select>
          </>
        ) : null}
      </div>
      <div role="status" aria-live="polite">
        {weight === "loading" ? (
          <p>Loading…</p>
        ) : weight === "failed" ? (
          <p>The answer could not be loaded. Choose the court again.</p>
        ) : weight ? (
          <>
            <p>
              {capital(
                RELATION[weight.relation]?.(from, on) ??
                  `How decisions of ${from} bear on ${on} has not been reviewed.`,
              )}
            </p>
            <p>{APPLIES[weight.state === "reviewed" ? weight.applies : "unassessed"]}</p>
            <p className="history-meta">As at {day(weight.on)}. This is not legal advice.</p>
          </>
        ) : null}
      </div>
    </details>
  );
}

/** The citations between this judgment and others, a page at a time, those with findings first. */
function Treated({ data }: { data: CaseLaw }) {
  const [pages, setPages] = useState<Citations[]>([data]);
  const [state, setState] = useState<"" | "loading" | "failed" | "restarted">("");
  const heading = useRef<HTMLHeadingElement>(null);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  function load(cursor: string | null, restarted = false) {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setState("loading");
    fetch(`/site/v1${record(data.source_id)}/case-law${cursor ? "?cursor=" + encodeURIComponent(cursor) : ""}`, {
      signal: controller.signal,
    })
      .then((answer) => {
        // The list changed since the page before: its start again, never a mix of the old and the new.
        if (answer.status === 409 && cursor) return load(null, true);
        if (!answer.ok) throw new Error(String(answer.status));
        return answer.json().then((page: Citations) => {
          setPages((before) => (cursor ? [...before, page] : [page]));
          setState(restarted ? "restarted" : "");
          // The button that was pressed is gone at the end of the list or after a restart.
          if (!page.next_cursor || restarted) heading.current?.focus();
        });
      })
      .catch((error) => {
        if (error.name !== "AbortError") setState("failed");
      });
  }
  const items = pages.flatMap((page) => page.findings);
  const names = {
    courts: Object.assign({}, ...pages.map((page) => page.courts)) as Named,
    matters: Object.assign({}, ...pages.map((page) => page.matters)) as Named,
  };
  const next = pages[pages.length - 1].next_cursor;
  const found = items.filter(assessed);
  const rest = items.filter((item) => !assessed(item));
  return (
    <section className="record-timeline caselaw" aria-labelledby="caselaw-treated">
      <h2 id="caselaw-treated" tabIndex={-1} ref={heading}>
        How judgments treat one another
      </h2>
      <p className="timeline-status">
        Each line is one reviewed finding: one opinion, one passage, one issue. A finding covers what reviewers had
        read on the day given, and nothing here says a judgment is good law as a whole.
      </p>
      {found.length ? (
        <ul className="caselaw-list">
          {found.map((item) => (
            <Findings key={item.citation_id} item={item} names={names} />
          ))}
        </ul>
      ) : (
        <p>No citation {next ? "read so far" : "here"} has a reviewed finding.</p>
      )}
      {rest.length ? (
        <details className="caselaw-rest">
          <summary>
            Not assessed: {rest.length} citation{rest.length === 1 ? "" : "s"}
            {next ? " so far" : ""}
          </summary>
          <p>Reviewers checked that one judgment cites the other. What it does with it has not been assessed.</p>
          <ul>
            {rest.map((item) => (
              <li key={item.citation_id}>
                {item.kind === "cites" ? "Cites " : "Cited by "}
                <Link to={record(item.source_id)}>{item.title}</Link>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
      <p role="status" aria-live="polite" className="timeline-more">
        {state === "restarted"
          ? "The list changed while you were reading, so it is shown again from the start."
          : state === "failed"
            ? "The rest of the list could not be loaded."
            : ""}
      </p>
      {next ? (
        <p>
          <button type="button" className="button outline" disabled={state === "loading"} onClick={() => load(next)}>
            {state === "loading" ? "Loading…" : state === "failed" ? "Try again" : "Show more citations"}
          </button>
        </p>
      ) : null}
    </section>
  );
}

export function CaseLawSection({ data }: { data?: CaseLaw }) {
  if (!data || (!data.propositions.length && !data.findings.length && !data.next_cursor))
    return null;
  return (
    <>
      {data.propositions.length ? (
        <section className="record-timeline caselaw" aria-labelledby="caselaw-decided">
          <h2 id="caselaw-decided">What it decided</h2>
          <p className="timeline-status">
            Passages two reviewers have checked, in the court's own words. This is not a summary of the case, and a
            passage that is not listed has not been reviewed.
          </p>
          <ol className="caselaw-list">
            {data.propositions.map((p) => (
              <li key={p.proposition_id}>
                {p.state === "reviewed" ? (
                  <>
                    <p className="caselaw-head">
                      <span className={"caselaw-role " + p.role}>{ROLE[p.role ?? "other"]}</span>
                      <span className="history-meta">
                        {capital(OPINION[p.opinion ?? "unknown"])}, <Para locator={p.locator} label={p.pinpoint} />
                      </span>
                    </p>
                    <p className="caselaw-issue">{capital(p.issue ?? "")}</p>
                    <blockquote>{p.quote}</blockquote>
                    {data.forums.length ? <InMyCourt proposition={p} forums={data.forums} /> : null}
                  </>
                ) : (
                  <p className="muted">
                    <Para locator={p.locator} label={p.pinpoint} />: a passage here is being reviewed again.
                  </p>
                )}
              </li>
            ))}
          </ol>
        </section>
      ) : null}
      {data.findings.length || data.next_cursor ? <Treated key={data.source_id} data={data} /> : null}
    </>
  );
}
