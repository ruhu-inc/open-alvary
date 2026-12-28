// What a reviewer confirmed of a document beside its text (DETAILS-1), on its public record page: how it
// was made, step by step, or a judgment's court, judges and parties, or a treaty's standing. What the copy
// does not state is said, never left blank. The gazette is under "Published in", once it is checked.
import { type ReactNode } from "react";
import type { Dated, RecordDetails, Source, TreatyParty } from "./site";

const ABSENT = { not_in_source: "Not stated in this copy", unknown: "Not yet known" };
const FORMS: Record<string, string> = {
  gazette_publication: "As published in the gazette",
  certified_copy: "Certified copy, before the gazette",
  official_reprint: "Official reprint",
  revised_edition: "Revised edition",
  law_report: "Law report",
  court_copy: "The court’s own copy",
  official_website: "From an official website",
  unofficial: "Unofficial copy",
};
const EFFECTS: Record<string, string> = {
  directly_applicable: "Applies directly in member states",
  requires_transposition: "Each member state must pass its own law",
  binding_on_addressees: "Binds those it is addressed to",
  non_binding: "Not binding",
};
const words = (value: string) =>
  value.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());

// As precisely as the record gives it, and as printed where that is all there is.
export function dated(date?: Dated | null): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date?.value ?? "");
  if (!date || !match) return date?.printed ?? "";
  const precision = date.precision ?? "day";
  return new Date(date.value + "T00:00:00Z").toLocaleDateString("en-GB", {
    timeZone: "UTC",
    year: "numeric",
    ...(precision === "year" ? {} : { month: "long" }),
    ...(precision === "day" ? { day: "numeric" } : {}),
  });
}

// A panel that opens and closes, its main fact always in view: it starts closed where the text has a
// Contents list under it, which a tall panel would push out of reach.
function Panel({
  title,
  fact,
  folded,
  children,
}: {
  title: string;
  fact?: string;
  folded: boolean;
  children: ReactNode;
}) {
  // Named directly, not by a reference to its heading: following that reference crashed Firefox (C14).
  return (
    <section className="info-panel record-fold" aria-label={title}>
      <details open={!folded}>
        <summary>
          <h2 className="panel-title">
            {title}
          </h2>
          {fact ? <span className="record-fact">{fact}</span> : null}
        </summary>
        {children}
      </details>
    </section>
  );
}

function Term({ name, children }: { name: string; children: ReactNode }) {
  return children ? (
    <>
      <dt>{name}</dt>
      <dd>{children}</dd>
    </>
  ) : null;
}

// A long list is folded, so that one case or treaty does not push the rest of the page away.
function Names({ items, noun }: { items: ReactNode[]; noun: string }) {
  if (!items.length) return null;
  const list = (
    <ul className="published-in">
      {items.map((item, i) => (
        <li key={i}>{item}</li>
      ))}
    </ul>
  );
  return items.length > 6 ? (
    <details className="record-names">
      <summary>
        Show all {items.length} {noun}
      </summary>
      {list}
    </details>
  ) : (
    list
  );
}

const notStated = (d: RecordDetails, name: string) =>
  d.not_stated?.includes(name) ? (
    <span className="doc-absent">{ABSENT.not_in_source}</span>
  ) : null;

// What the full record says of the text itself: its full title, its version and the copy it was read from.
function TextRows({ source: s, details: d }: { source: Source; details: RecordDetails }) {
  const full = d.full_title && d.full_title !== s.title ? d.full_title : null;
  return (
    <>
      <Term name={d.court ? "Full case name" : "Full title"}>{full ?? notStated(d, "full_title")}</Term>
      <Term name="Version">{d.version}</Term>
      <Term name="This copy">{FORMS[d.form] ?? words(d.form)}</Term>
    </>
  );
}

function Steps({ details: d }: { details: RecordDetails }) {
  if (!d.steps?.length) return null;
  return (
    <ol className="doc-steps">
      {d.steps.map((step, i) => (
        <li key={i} className={step.absent ? "doc-step-missing" : ""}>
          <span className="doc-step-name">{step.name}</span>
          <span className="doc-step-date">
            {step.absent ? (
              <span className="doc-absent">{ABSENT[step.absent]}</span>
            ) : (
              dated(step.date)
            )}
          </span>
          {step.signed_by ? (
            <span className="doc-step-by">
              {[step.signed_by.name, step.signed_by.office].filter(Boolean).join(", ")}
            </span>
          ) : null}
        </li>
      ))}
    </ol>
  );
}

// The step that made it law, as the panel's one line.
const MADE = ["assented", "promulgated", "made", "signed", "adopted"];
function madeOn(d: RecordDetails): string | undefined {
  const step = MADE.map((kind) => d.steps?.find((s) => s.kind === kind && s.date)).find(Boolean);
  return step ? `${step.name}, ${dated(step.date)}` : undefined;
}

function Made({ source: s, details: d, folded }: { source: Source; details: RecordDetails; folded: boolean }) {
  const signed = d.signed_by
    ? [d.signed_by.name, d.signed_by.office].filter(Boolean).join(", ")
    : null;
  return (
    <Panel title="How it was made" fact={madeOn(d)} folded={folded}>
      <Steps details={d} />
      <dl>
        <Term name="Enacted from">{d.bill ?? notStated(d, "bill")}</Term>
        <Term name="Made under">
          {d.made_under?.length ? (
            <Names items={d.made_under} noun="laws" />
          ) : (
            notStated(d, "made_under")
          )}
        </Term>
        <Term name="Made by">{d.maker ?? notStated(d, "maker")}</Term>
        <Term name="Signed by">{signed ?? notStated(d, "signed_by")}</Term>
        <TextRows source={s} details={d} />
      </dl>
    </Panel>
  );
}

function Case({ source: s, details: d, folded }: { source: Source; details: RecordDetails; folded: boolean }) {
  const court = [d.court?.name, d.court?.division, d.court?.seat].filter(Boolean).join(", ");
  const members = (list?: { name: string; role: string }[]) =>
    (list ?? []).map((m) => (
      <>
        {m.name} <span className="doc-role">{words(m.role).toLowerCase()}</span>
      </>
    ));
  return (
    <Panel title="The case" fact={court} folded={folded}>
      <dl>
        <Term name="Case number">{d.case_numbers?.join("; ") || notStated(d, "case_numbers")}</Term>
        <Term name="Judges">
          {d.judges?.length ? <Names items={members(d.judges)} noun="judges" /> : notStated(d, "judges")}
        </Term>
        <Term name="Parties">
          {d.case_parties?.length ? (
            <Names items={members(d.case_parties)} noun="parties" />
          ) : (
            notStated(d, "case_parties")
          )}
        </Term>
        <Term name="Outcome">{d.outcome?.map(words).join("; ")}</Term>
        <TextRows source={s} details={d} />
      </dl>
      <Steps details={d} />
    </Panel>
  );
}

function standing(p: TreatyParty): string {
  return [
    p.signed ? `signed ${dated(p.signed)}` : "",
    p.ratified ? `ratified ${dated(p.ratified)}` : "",
    p.acceded ? `acceded ${dated(p.acceded)}` : "",
    p.denounced ? `denounced ${dated(p.denounced)}` : "",
  ]
    .filter(Boolean)
    .join(", ");
}

function Treaty({ source: s, folded }: { source: Source; folded: boolean }) {
  const t = s.treaty;
  if (!t || !(t.adopted_by || t.depositary || t.entered_into_force || t.parties?.length)) return null;
  return (
    <Panel
      title="The treaty"
      fact={t.entered_into_force ? `Entered into force ${dated(t.entered_into_force)}` : undefined}
      folded={folded}
    >
      <dl>
        <Term name="Adopted by">{t.adopted_by}</Term>
        <Term name="Depositary">{t.depositary}</Term>
        <Term name="Parties recorded">
          {t.parties?.length ? (
            <Names
              noun="parties"
              items={t.parties.map((p) => (
                <>
                  {p.party} {standing(p) ? <span className="doc-role">{standing(p)}</span> : null}
                </>
              ))}
            />
          ) : null}
        </Term>
      </dl>
      {t.parties?.length ? (
        <p className="doc-panel-note">
          {t.parties_complete_as_of
            ? `Complete as of ${dated({ value: t.parties_complete_as_of })}.`
            : "A state missing from this list may still be a party."}
        </p>
      ) : null}
    </Panel>
  );
}

function Regional({ source: s, folded }: { source: Source; folded: boolean }) {
  const r = s.regional;
  if (!r) return null;
  return (
    <Panel title="Legal effect" fact={EFFECTS[r.legal_effect] ?? words(r.legal_effect)} folded={folded}>
      <dl>
        <Term name="Adopted by">{r.organ}</Term>
        <Term name="To be carried into national law by">
          {r.transposition_deadline ? dated({ value: r.transposition_deadline }) : null}
        </Term>
      </dl>
    </Panel>
  );
}

// A law's number, in "About this record"; the rest is in the panels.
export function NumberRow({ source: s }: { source: Source }) {
  const d = s.details;
  return d && !d.court ? <Term name="Number">{d.number ?? notStated(d, "number")}</Term> : null;
}

export function ReviewedDetails({ source: s, folded }: { source: Source; folded: boolean }) {
  const d = s.details;
  return (
    <>
      <Treaty source={s} folded={folded} />
      <Regional source={s} folded={folded} />
      {d?.court ? (
        <Case source={s} details={d} folded={folded} />
      ) : d ? (
        <Made source={s} details={d} folded={folded} />
      ) : null}
    </>
  );
}
