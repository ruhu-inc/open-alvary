// A judgment's page: what its opinions decided, passage by passage (reviewed propositions), and how it
// and other public judgments treat one another (reviewed findings on a citation). Both are narrow on
// purpose: one passage, one opinion, one issue. Nothing here says a judgment is good law or bad law as
// a whole. Read from the website's own route (GET /site/v1/sources/{id}/case-law).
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
export type CaseLaw = {
  source_id: string;
  propositions: Proposition[];
  findings: CitationFindings[];
  more_findings: boolean;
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
const TREATMENT: Record<string, string> = {
  follows: "follows",
  applies: "applies",
  distinguishes: "distinguishes",
  doubts: "doubts",
  overrules: "overrules",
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

function limit(f: Finding) {
  const parts = [
    f.forum ? `the court ${f.forum}` : "",
    f.matter ? `${f.matter} matters` : "",
  ].filter(Boolean);
  return parts.length ? ` Limited to ${parts.join(" and ")}.` : "";
}

function Findings({ item }: { item: CitationFindings }) {
  // Which judgment speaks: the citing one. On the cited judgment's page that is the other record.
  const citing = item.kind === "cites" ? "This judgment" : item.title;
  const cited = item.kind === "cites" ? item.title : "this judgment";
  return (
    <li>
      <p className="caselaw-pair">
        {item.kind === "cites" ? "Cites " : "Cited by "}
        <Link to={"/sources/" + encodeURIComponent(item.source_id)}>
          {item.title}
        </Link>
      </p>
      <ul>
        {item.treatments.map((f) => (
          <li key={f.id}>
            {capital(OPINION[f.opinion] ?? "an opinion")} of{" "}
            {citing === "This judgment" ? "this judgment" : citing}, at
            paragraph {paragraphOf(f.citing_locator)},{" "}
            <strong>{TREATMENT[f.treatment ?? ""] ?? f.treatment}</strong>{" "}
            paragraph {paragraphOf(f.cited_locator)} of {cited} on {f.issue}.
            {limit(f)}
          </li>
        ))}
        {item.procedure.map((f) => (
          <li key={f.id}>
            The order was <strong>{f.outcome}</strong> ({f.order_scope}), at
            paragraph {paragraphOf(f.citing_locator)} of{" "}
            {citing === "This judgment" ? "this judgment" : citing}. This is
            what happened to the order, not a view of the law.
          </li>
        ))}
        {item.unresolved.map((f) => (
          <li key={f.id} className="muted">
            On {f.issue}, at paragraph {paragraphOf(f.citing_locator)}:{" "}
            {f.state === "contested"
              ? "reviewers disagree, so no conclusion is given."
              : "being assessed again, so no conclusion is given."}
          </li>
        ))}
      </ul>
    </li>
  );
}

export function CaseLawSection({ data }: { data?: CaseLaw }) {
  if (!data || (!data.propositions.length && !data.findings.length))
    return null;
  return (
    <>
      {data.propositions.length ? (
        <section
          className="record-timeline caselaw"
          aria-labelledby="caselaw-decided"
        >
          <h2 id="caselaw-decided">What it decided</h2>
          <p className="timeline-status">
            Passages two reviewers have checked, in the court's own words. This
            is not a summary of the case, and a passage that is not listed has
            not been reviewed.
          </p>
          <ol className="caselaw-list">
            {data.propositions.map((p) => (
              <li key={p.proposition_id}>
                {p.state === "reviewed" ? (
                  <>
                    <p className="caselaw-head">
                      <span className={"caselaw-role " + p.role}>
                        {ROLE[p.role ?? "other"]}
                      </span>
                      <span className="history-meta">
                        {capital(OPINION[p.opinion ?? "unknown"])}, paragraph{" "}
                        {p.pinpoint ?? paragraphOf(p.locator)}
                      </span>
                    </p>
                    <p className="caselaw-issue">{capital(p.issue ?? "")}</p>
                    <blockquote>{p.quote}</blockquote>
                  </>
                ) : (
                  <p className="muted">
                    Paragraph {p.pinpoint ?? paragraphOf(p.locator)}: a passage
                    here is being reviewed again.
                  </p>
                )}
              </li>
            ))}
          </ol>
        </section>
      ) : null}
      {data.findings.length ? (
        <section
          className="record-timeline caselaw"
          aria-labelledby="caselaw-treated"
        >
          <h2 id="caselaw-treated">How judgments treat one another</h2>
          <p className="timeline-status">
            Each line is one reviewed finding: one opinion, one passage, one
            issue. A citation with no finding says nothing either way, and
            nothing here says a judgment is good law as a whole.
          </p>
          <ul className="caselaw-list">
            {data.findings.map((item) => (
              <Findings key={item.citation_id} item={item} />
            ))}
          </ul>
          {data.more_findings ? (
            <p className="timeline-more">
              More citations have findings than are shown here.
            </p>
          ) : null}
        </section>
      ) : null}
    </>
  );
}
