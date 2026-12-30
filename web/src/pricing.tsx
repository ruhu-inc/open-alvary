// The public price list (/pricing), from the plans the console and the API publish (accounts/tiers.json, copied by
// scripts.docs_reference). Stripe holds the price that is charged; checkout shows it again before anyone pays.
// What the assistant includes is said only where the assistant is offered.
import { Fragment, type ReactNode, useEffect, useState } from "react";
import { Check, Minus, Plus } from "lucide-react";
import { askState } from "./ask";
import { Link } from "./site";
import plansJson from "./docs/data/plans.json";
import "./pricing.css";

type Plan = {
  id: string;
  name: string;
  allowance: {
    members: number;
    requests_per_minute: number;
    bytes_per_day: number;
    jurisdictions?: number;
    ai_messages: number;
    watches: number;
    digest: string;
    shared_watches: boolean;
    webhook_endpoints: number;
  };
  listing: { order: number; usd?: { month: number; year: number } };
};

const PLANS = [...(plansJson as Plan[])].sort((a, b) => a.listing.order - b.listing.order);
const plan = (id: string) => PLANS.find((p) => p.id === id)!;
const [STARTER, PRO, SMALL, TEAM, ENTERPRISE] = ["starter", "developer", "small-team", "team", "enterprise"].map(plan);
const ALL = [STARTER, PRO, SMALL, TEAM, ENTERPRISE];

const n = (v: number) => v.toLocaleString("en");
const usd = (v: number) => "$" + n(v);
const data = (v: number) => (v >= 1e9 ? `${n(v / 1e9)} GB` : `${n(v / 1e6)} MB`);
const count = (v: number, one: string, many = one + "s") => `${n(v)} ${v === 1 ? one : many}`;
const times = (a: Plan, b: Plan, of: "ai_messages" | "requests_per_minute") => n(a.allowance[of] / b.allowance[of]);
const people = (p: Plan) =>
  `${count(p.allowance.members, "member")}, ${count(p.allowance.jurisdictions ?? 0, "jurisdiction")}`;
const watching = (p: Plan) => `${count(p.allowance.watches, "monitor")}, ${p.allowance.digest} digest`;
const hooks = (p: Plan) => count(p.allowance.webhook_endpoints, "webhook");

// Each card: whom it is for, what it builds on, and what it adds. A null is left out. Starter has no card: it is
// offered in the line above them and compared in the table.
const cards = (ask: boolean): { plan: Plan; for: string; lead: string; adds: (string | null)[] }[] => [
  {
    plan: PRO,
    for: "For one person, or one small product.",
    lead: "Includes",
    adds: [
      ask ? `AI assistant, with ${times(PRO, STARTER, "ai_messages")} times Starter’s usage` : null,
      "1 jurisdiction of your choice, and others at Starter’s speed",
      `API and MCP access, at ${times(PRO, STARTER, "requests_per_minute")} times Starter’s speed`,
      watching(PRO),
      hooks(PRO),
    ],
  },
  {
    plan: SMALL,
    for: "For firms and teams of up to three.",
    lead: "Everything in Pro, and",
    adds: [
      people(SMALL),
      ask ? `${times(SMALL, PRO, "ai_messages")} times Pro’s AI usage, shared` : null,
      "Monitors shared by the team",
      hooks(SMALL),
    ],
  },
  {
    plan: TEAM,
    for: "For organisations with steady traffic.",
    lead: "Everything in Small team, and",
    adds: [
      people(TEAM),
      ask ? `${times(TEAM, PRO, "ai_messages")} times Pro’s AI usage, shared` : null,
      `${times(TEAM, STARTER, "requests_per_minute")} times Starter’s API speed`,
      "Yearly payment by invoice",
    ],
  },
  {
    plan: ENTERPRISE,
    for: "For large or critical use.",
    lead: "Everything in Team, and",
    adds: [
      `${ENTERPRISE.allowance.members} or more members`,
      "Every jurisdiction, including new ones",
      ask ? "AI usage and API limits set for your use" : "API limits set for your use",
      "Payment by invoice",
      "A named contact",
    ],
  },
];

type Row = [string, (p: Plan) => string | boolean];
const agreed = (p: Plan, said: string) => (p === ENTERPRISE ? "Set for your use" : said);
const compared = (ask: boolean): [string, Row[]][] => [
  [
    "Your organisation",
    [
      ["Members", (p) => (p === ENTERPRISE ? `${p.allowance.members} or more` : n(p.allowance.members))],
      ["Jurisdictions at full speed", (p) => (p.allowance.jurisdictions ? n(p.allowance.jurisdictions) : "All")],
      ["Regional law: African Union, ECOWAS, OHADA, EAC", () => true],
      [
        "Other jurisdictions over the API",
        (p) => (p === STARTER ? false : p === ENTERPRISE ? "All included" : "At Starter speed"),
      ],
      ["Audit log", () => true],
    ],
  ],
  ...((ask
    ? [
        [
          "Assistant",
          [
            [
              "AI usage each month",
              (p: Plan) =>
                p === STARTER
                  ? "Starting amount"
                  : agreed(p, `${times(p, STARTER, "ai_messages")} times Starter${p.allowance.members > 1 ? ", shared" : ""}`),
            ],
            ["Jurisdictions the assistant covers", () => "Nigeria for now"],
            ["Every quotation checked against the text", () => true],
          ],
        ],
      ]
    : []) as [string, Row[]][]),
  [
    "API and MCP",
    [
      ["REST API and MCP", () => true],
      ["Requests a minute", (p) => agreed(p, n(p.allowance.requests_per_minute))],
      ["Data a day", (p) => agreed(p, data(p.allowance.bytes_per_day))],
    ],
  ],
  [
    "Keeping up with changes",
    [
      ["Monitors", (p) => n(p.allowance.watches)],
      ["Digest", (p) => (p.allowance.digest === "daily" ? "Daily" : "Weekly")],
      ["Shared with your team", (p) => p.allowance.shared_watches],
      ["Webhooks", (p) => (p.allowance.webhook_endpoints ? n(p.allowance.webhook_endpoints) : false)],
    ],
  ],
  [
    "Billing and support",
    [
      ["Pay by card", (p) => p !== STARTER],
      ["Pay by invoice", (p) => (p === TEAM ? "Yearly" : p === ENTERPRISE)],
      ["Named contact", (p) => p === ENTERPRISE],
    ],
  ],
];

const questions = (ask: boolean): [string, string][] => [
  [
    "If the law is free, what do plans pay for?",
    `The infrastructure${ask ? ", computing and AI behind the assistant," : " and computing behind"} the API and MCP. Reading and searching the law on this website is free for everyone, with or without an account.`,
  ],
  [
    "What counts as a jurisdiction?",
    "A country whose law you read, with its states, provinces and local law. It is not where you are based. The law of the African Union and of regional bodies such as ECOWAS, OHADA and the EAC is in every plan.",
  ],
  [
    "Can I use a jurisdiction outside my plan?",
    "On this website, always. Over the API and MCP, paid plans can still read other jurisdictions at Starter’s speed. Starter reads one jurisdiction, Nigeria to begin with, which you can change once a month.",
  ],
  [
    "What happens when I reach a limit?",
    "Nothing extra is charged. The API refuses the request and says how long to wait." +
      (ask
        ? " The assistant warns you at 80%, then pauses at 100% until the first of the next month, or until you move to a larger plan."
        : ""),
  ],
  ...((ask
    ? [
        [
          "How is AI usage counted?",
          "By the AI computing each message takes: how much the AI models read and write, and which models do the work. A short follow-up uses little and long research uses more. An answer that fails is not counted. API and MCP requests do not use it.",
        ],
      ]
    : []) as [string, string][]),
  [
    "Can I cancel?",
    "Yes. Paid plans renew until you cancel. You keep the plan to the end of the period you paid for, then move to Starter.",
  ],
  [
    "How do I pay?",
    "By card or another way shown at checkout, such as Apple Pay or Google Pay. Stripe takes the payment through its Link service, so your receipt and bank statement say Link. Any tax due is added before you pay. Team can also pay yearly by bank transfer, on an invoice.",
  ],
];

function Said({ value }: { value: string | boolean }): ReactNode {
  if (typeof value === "string") return value;
  return value ? (
    <>
      <Check className="price-tick" size={16} aria-hidden="true" />
      <span className="visually-hidden">Included</span>
    </>
  ) : (
    <>
      <Minus className="price-no" size={14} aria-hidden="true" />
      <span className="visually-hidden">Not included</span>
    </>
  );
}

function Period({ yearly, choose, saving }: { yearly: boolean; choose: (yearly: boolean) => void; saving?: boolean }) {
  return (
    <div className="price-toggle" role="group" aria-label="Billing period">
      <button type="button" aria-pressed={!yearly} onClick={() => choose(false)}>
        Monthly
      </button>
      <button type="button" aria-pressed={yearly} onClick={() => choose(true)}>
        Yearly{saving ? <small>2 months free</small> : null}
      </button>
    </div>
  );
}

const CONTACT = "mailto:hello@ruhu.ai?subject=OpenAlvary%20Enterprise";

export function PricingPage() {
  const [yearly, setYearly] = useState(false);
  const [ask, setAsk] = useState(true);
  const [waiting, setWaiting] = useState(true);
  useEffect(() => {
    let here = true;
    void askState().then((s) => {
      if (!here) return;
      setAsk(s !== "off" && s !== "unreachable");
      setWaiting(false);
    });
    return () => {
      here = false;
    };
  }, []);
  return (
    <div className="pricing" data-waiting={waiting || undefined}>
      <div className="price-head">
        <div>
          <div className="eyebrow">PRICING</div>
          <h1>
            The law is free.{" "}
            <br />
            Plans pay for the platform.
          </h1>
          <p className="lead">
            Read and search the law on this site without an account. Choose a plan for {ask ? "the assistant, " : ""}the API and
            MCP.
          </p>
        </div>
        <Period yearly={yearly} choose={setYearly} saving />
      </div>
      <p className="price-free">
        <b>Just trying it out?</b> Starter is free, with no card needed. <a href="/console">Start free</a>
      </p>
      <div className="price-plans">
        {cards(ask).map(({ plan: p, lead, adds, for: whom }) => {
          const price = p.listing.usd;
          return (
            <section key={p.id} className="price-plan" aria-labelledby={`plan-${p.id}`}>
              <h2 id={`plan-${p.id}`}>{p.name}</h2>
              <p className="price-for">{whom}</p>
              <div className="price-amount">
                {price ? usd(yearly ? price.year : price.month) : "Custom"}
                {price ? <small>/ {yearly ? "year" : "month"}</small> : null}
              </div>
              <div className="price-note">
                {!price
                  ? "Agreed with you"
                  : yearly
                    ? `saves ${usd(price.month * 12 - price.year)} on monthly`
                    : `or ${usd(price.year)} a year`}
              </div>
              <a className={"button " + (p === PRO ? "primary" : "outline")} href={price ? "/console/access" : CONTACT}>
                {price ? `Choose ${p.name}` : "Contact us"}
              </a>
              <p className="price-lead">{lead}</p>
              <ul>
                {adds.map((said) =>
                  said ? (
                    <li key={said}>
                      <Check className="price-tick" size={16} aria-hidden="true" />
                      <span>{said}</span>
                    </li>
                  ) : null,
                )}
              </ul>
            </section>
          );
        })}
      </div>
      <p className="price-tax">
        Prices are in US dollars and don’t include tax. Any VAT or sales tax due is added at checkout, before you pay.
      </p>
      <p className="price-fine">
        A jurisdiction is a country whose law you read, not where you are based.{" "}
        Buying a plan follows the <Link to="/plan-terms">paid plan terms</Link>.
      </p>

      {ask ? (
        <section className="price-usage" aria-labelledby="price-usage-title">
          <div>
            <h2 id="price-usage-title">AI usage</h2>
            <p>Your plan includes AI usage for each month. A short follow-up uses a little. Long research uses more.</p>
          </div>
          <div className="price-meter-card">
            <div>
              <b>AI usage this month</b>
              <span>Example</span>
            </div>
            <div>
              <b>32% used</b>
              <span>Resets on the 1st</span>
            </div>
            <div className="price-meter" role="img" aria-label="Example: 32% of the month’s AI usage is used">
              <span />
            </div>
            <ul>
              <li>You are warned at 80%.</li>
              <li>At 100% the assistant pauses until the month resets. Nothing extra is charged.</li>
              <li>In a shared plan, owners see each member’s share, never what anyone asked.</li>
            </ul>
          </div>
        </section>
      ) : null}

      <section className="price-compare">
        <h2 id="price-compare-title">Compare plans</h2>
        <div className="price-table" tabIndex={0} role="region" aria-labelledby="price-compare-title">
          <table>
            <thead>
              <tr>
                <td />
                {ALL.map((p) => (
                  <th key={p.id} scope="col">
                    {p.name}
                  </th>
                ))}
              </tr>
              <tr>
                <td>
                  <Period yearly={yearly} choose={setYearly} />
                </td>
                {ALL.map((p) => {
                  const price = p.listing.usd;
                  return (
                    <td key={p.id}>
                      <div className="price-small">
                        {price ? `${usd(yearly ? price.year : price.month)} / ${yearly ? "year" : "month"}` : p === STARTER ? "Free" : "Custom"}
                      </div>
                      <a
                        className={"button " + (p === PRO ? "primary" : "outline")}
                        href={price ? "/console/access" : p === STARTER ? "/console" : CONTACT}
                      >
                        {price ? "Choose" : p === STARTER ? "Start free" : "Contact us"}
                        {price ? <span className="visually-hidden"> {p.name}</span> : null}
                      </a>
                    </td>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {compared(ask).map(([group, rows]) => (
                <Fragment key={group}>
                  <tr className="price-group">
                    <th colSpan={ALL.length + 1} scope="colgroup">
                      <span>{group}</span>
                    </th>
                  </tr>
                  {rows.map(([name, said]) => (
                    <tr key={name}>
                      <th scope="row">{name}</th>
                      {ALL.map((p) => (
                        <td key={p.id}>
                          <Said value={said(p)} />
                        </td>
                      ))}
                    </tr>
                  ))}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="price-faq">
        <div>
          <h2>
            Questions{" "}
            <br />
            about plans
          </h2>
          <p>
            Something else? Write to <a href="mailto:hello@ruhu.ai">hello@ruhu.ai</a>.
          </p>
        </div>
        <div>
          {questions(ask).map(([q, a], i) => (
            <details key={q} open={i === 0}>
              <summary>
                {q}
                <Plus size={18} aria-hidden="true" />
                <Minus size={18} aria-hidden="true" />
              </summary>
              <p>{a}</p>
            </details>
          ))}
        </div>
      </section>
    </div>
  );
}
