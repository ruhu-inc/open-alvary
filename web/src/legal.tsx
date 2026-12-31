// The documents people accept when they create a developer account (D25): terms of service, the
// acceptable use policy and the privacy notice. Their version is the date in accounts/policies.py;
// a new version is a new date, which people accept at their next sign-in.

import React from "react";
import { IN_FORCE, NEW_VERSION, TAKES_EFFECT, newInForce, newPath, onDay } from "./policy-dates";
import { Link, PageTitle } from "./site";

// Approved by the owner on 2026-10-16 (terms, acceptable use, privacy, and the security page's
// disclosure terms); version 2026-10-18 (data a day in the terms, no request logs for the API and MCP
// in the privacy notice) approved on 2026-10-18; version 2026-10-21 (no query strings in website request
// logs and the Referrer-Policy in the privacy notice; keeping copies in the acceptable use policy)
// approved on 2026-10-21; version 2026-10-22 (serving your own users, what you send us, notice of
// changes to the terms and to limits, the scope of a suspension; searches in the acceptable use policy)
// approved on 2026-10-22; version 2026-10-27 (OpenAlvary is not the publisher of the corpus: its copies,
// each checked against the official copy, link to it, and the official copy prevails; the owner's own
// words) approved on 2026-10-27; version 2026-11-02 (the website's daily totals in the privacy notice and
// the acceptable use policy) approved on 2026-11-02; version 2026-11-03 (the estimate of different visitors
// in the privacy notice) approved on 2026-11-02; version 2026-11-22 (Law check receipts in the terms,
// Law check first-party service in the acceptable use policy, and Law check browser/check privacy in the
// privacy notice, LC-10) approved on 2026-11-23; version 2026-11-29 (Law check: Gemini Nano on the
// reader's computer, the searches Ask AI sends, and the call log, in the privacy notice; the tools without
// a count in the acceptable use policy) approved on 2026-11-29; version 2026-11-30 (Law check's example
// questions answered by Gemini in Google's cloud, with reCAPTCHA, outside the EEA, UK and Switzerland,
// in the privacy notice) approved on 2026-11-29; version 2026-12-06 (reader reports, citation copies counted,
// and what best describes a developer and where they work, in the privacy notice; wording approved by the
// owner on 2026-12-05, dated the day it took effect); version 2026-12-29 (Ask and OpenAI, and payments by Stripe,
// in the privacy notice; the paid plan terms are new) approved on 2026-12-29, its lines on changing plan and on
// card retries corrected the same night, and never released; version 2026-12-30 takes its place (Link, a Stripe
// company, is the merchant of record for plans paid online, and Ruhu, Inc. the seller: price and tax, refunds, invoices and questions in the plan terms, and
// Stripe's part in the privacy notice), approved on 2026-12-30 and never released; version 2026-12-31 takes its place (the terms of
// service: no promise that a text or an answer is right, limits on what can be claimed, claims a customer causes,
// disputes, and Starter free; the plan terms: business use and a full year from payment; the privacy notice:
// monitors in downloads, and agreements to buy), its limits approved by the owner on 2026-12-31. A new version starts as a draft again: set this to false until it is
// approved.
const APPROVED = true;
// The paid plan terms' own version: accounts/policies.py, PLAN_TERMS.
export const PLAN_TERMS_VERSION = "2026-12-31";
export const OPERATOR = "Ruhu, Inc.";
export const ADDRESS = "1111B South Governors Ave, STE 52865, Dover, DE 19904, United States";

type StatusProps = { version?: string; path?: string; effect?: string };

// Which version this is and whether it is in force. `path` is the document's address, for the link between the
// version in force and the one that takes its place.
export function Status({ version = newInForce() ? NEW_VERSION : IN_FORCE, path, effect = "In effect for developer accounts." }: StatusProps) {
  const waiting = !newInForce();
  return (
    <div className="legal-status" role="note">
      <p>
        <b>Version {version}.</b>{" "}
        {!APPROVED && version === NEW_VERSION
          ? "Draft for review: not yet in effect."
          : waiting && version === NEW_VERSION
            ? `Takes effect on ${onDay(TAKES_EFFECT)}.`
            : effect}
      </p>
      {!waiting || !path ? null : version === NEW_VERSION ? (
        <p>
          Until then, <Link to={path}>version {IN_FORCE}</Link> applies.
        </p>
      ) : (
        <p>
          A new version takes its place on {onDay(TAKES_EFFECT)}. <Link to={`${path}/next`}>Read the new version</Link>
        </p>
      )}
    </div>
  );
}

// Ruhu, Inc.'s own addresses, as on its legal pages: legal matters and privacy.
export const LEGAL_EMAIL = "hello@ruhu.ai";
export const PRIVACY_EMAIL = "privacy@ruhu.ai";

export function Email({ address }: { address: string }) {
  return <a href={`mailto:${address}`}>{address}</a>;
}

export function Terms() {
  // A link to one section, as the console's to the limits, opens there: the page is drawn after it loads.
  React.useEffect(() => {
    if (location.hash === "#limits") document.getElementById("limits")?.scrollIntoView({ block: "start" });
  }, []);
  return (
    <div className="page legal">
      <PageTitle label="TERMS OF SERVICE" title="Terms of service.">
        For accounts, the console, the API, MCP and Ask. Reading the website needs no
        account and is not covered by these terms.
      </PageTitle>
      <Status version={NEW_VERSION} path="/terms" />
      <section>
        <h2>1. Who we are</h2>
        <p>
          OpenAlvary is operated by {OPERATOR}, a Delaware company whose registered address is {ADDRESS}{" "}
          ("we", "us"). These terms are an agreement between us and you,
          the person creating or using a developer account, and, where you act for an organisation, that
          organisation too.
        </p>
      </section>
      <section>
        <h2>2. What these terms cover</h2>
        <p>
          The developer console at open.alvary.ai/console, the REST API and MCP server at api.open.alvary.ai, and
          Ask at open.alvary.ai/ask (together, "the services"). Searching and reading
          the website stay open to everyone without an account.
        </p>
      </section>
      <section>
        <h2>3. Your account and organisations</h2>
        <p>
          Sign in with a method you control and keep it secure. Your account is for you alone. Access,
          keys and usage belong to organisations: whoever owns an organisation decides who joins it and
          which roles they hold, and is responsible for its members' use of the services.
        </p>
        <p>
          Tell us at once if you think someone else has used your account or a key, and revoke the key in the
          console.
        </p>
      </section>
      <section>
        <h2>4. Access, plans and limits</h2>
        <p>
          The API and MCP are for organisations with access. We grant access, including any
          free or reduced access for public-interest work, at our discretion, for the jurisdictions and
          period we state. Each plan has limits on requests and on how much data you receive each day, which
          we publish. We may raise them at any time. We lower them only with 30 days' notice by email, unless
          we must act sooner to protect the service, and then we say why.
        </p>
        <p>
          Starter is free. We charge your organisation only after an owner agrees to a plan, its price and the{" "}
          <Link to="/plan-terms">paid plan terms</Link>. Continuing to use the services never puts you on a paid
          plan.
        </p>
      </section>
      <section>
        <h2>5. Keys and connected apps</h2>
        <p>
          API keys are secrets. Keep them in a password manager or your server's secret store, never in
          browser code, public repositories or shared documents. Don't share keys outside your organisation.
          Apps you connect, such as Claude or ChatGPT, act for you and your organisation within the access you
          approve; you can disconnect them at any time.
        </p>
      </section>
      <section>
        <h2>6. What you send us</h2>
        <p>
          We use what your organisation sends the API and MCP only to answer that request. We don't keep it or
          share it, and we don't use it to train anything. The <Link to={newPath("/privacy")}>privacy notice</Link> says
          what we do keep, such as usage totals and the monitors you create.
        </p>
        <p>
          Ask sends your messages to OpenAI, as the privacy notice explains. Leave names, private details and
          client information out of what you ask.
        </p>
      </section>
      <section>
        <h2>7. The corpus and its rights</h2>
        <p>
          Access controls how you reach the corpus, not the rights in it. Each record says what may be
          reused and on what conditions; follow them, including attribution. Metadata is published under the
          licence stated on the Releases page. Nothing in these terms grants rights in documents published by
          others.
        </p>
        <p>
          OpenAlvary is not the publisher of the laws, regulations and judgments in the corpus. They are
          published by the bodies that issue them, such as a country’s Official Gazette, its parliament or its
          courts. OpenAlvary makes copies of those official texts available, each checked against the
          official copy, and every record links to the official copy at its publisher. Where a copy here
          differs from the official copy, the official copy prevails.
        </p>
        <p>
          OpenAlvary is a source of legal information, not legal advice. Coverage is incomplete, and a record
          may not reflect the latest amendment. The official source prevails; check it before relying on any
          text.
        </p>
        <p>
          <b>Law check receipts.</b> A Law check receipt is OpenAlvary's signed record of one check: which
          words were looked for in a named section of a text OpenAlvary publishes, and what OpenAlvary's
          record listed about that text on the date checked. A receipt is provided as is with no warranty, is
          not legal advice, and does not certify compliance, validity, or that a law is in force. If you keep
          or display a receipt and a later re-check finds that no published text is available for it, stop
          showing the published text carried in that receipt.
        </p>
      </section>
      <section>
        <h2>8. Acceptable use</h2>
        <p>
          Use the services within the <Link to={newPath("/acceptable-use")}>acceptable use policy</Link>, which is part of
          these terms.
        </p>
      </section>
      <section>
        <h2>9. Suspension and closing</h2>
        <p>
          We may suspend or end an account, an organisation, a key or a connection that breaks these terms or
          endangers the service or others, telling you why unless the law or security prevents it. We act on
          the narrowest scope that deals with the problem, a key or a connection before a whole organisation.
          Unless the risk is urgent, we tell you first and give you a chance to fix it. You can appeal by
          writing to <Email address={LEGAL_EMAIL} />. You may close your account at any time in the console.
        </p>
      </section>
      <section>
        <h2>10. No promise that a text or an answer is right</h2>
        <p>
          We provide the services, including Ask, as they are and as available. To the extent the law allows, we
          give no warranty of any kind, including that a text, legal status, search result or AI answer is
          accurate, complete, current or fit for your purpose.
        </p>
        <p>
          Ask uses AI. It can misstate the law, miss a change or cite the wrong text. You are responsible for
          checking what it says before you act on it or let anyone else rely on it.
        </p>
      </section>
      <section id="limits">
        <h2>11. Limits on what you can claim from us</h2>
        <p>
          <b>Please read this section: it limits our liability to you.</b>
        </p>
        <p>
          <b>
            Ask and OpenAlvary give general legal information, not legal advice. We are not your lawyer. You must
            check the official text and take advice from a qualified lawyer before you act. To the extent the law
            allows, we are not liable for any loss from relying on an answer, a text or a legal status.
          </b>
        </p>
        <p>
          To the extent the law allows, we are also not liable for lost profit, revenue, business, goodwill or
          data, for the outcome of a case or transaction, for the cost of replacement services, or for any
          indirect or consequential loss, even if we were told it could happen.
        </p>
        <p>
          <b>
            If a court decides that we are liable despite this, the most you can claim, in total, is what you paid
            for the plan for the month or year in which the problem happened.
          </b>
        </p>
        <p>
          These limits do not apply to fraud, wilful misconduct, gross negligence, death or personal injury caused
          by negligence, refunds we owe you, or anything the law does not let us limit.
        </p>
      </section>
      <section>
        <h2>12. Claims you cause</h2>
        <p>
          If someone else brings a claim against us because of what you or your users sent to the services, an app
          or advice you gave to others using them, or your breach of these terms, you will pay the resulting
          damages and reasonable legal costs. This does not apply to the extent that we caused the claim. We will
          tell you about it promptly and let you take part in the defence.
        </p>
      </section>
      <section>
        <h2>13. Claims are against the company only</h2>
        <p>
          Your agreement is with {OPERATOR} only. To the extent the law allows, you will not bring a claim
          connected with the services against its directors, officers, employees or shareholders personally.
        </p>
      </section>
      <section>
        <h2>14. Events outside our control</h2>
        <p>
          We are not responsible for delay or failure caused by something outside our reasonable control, including
          failures of hosting, payment, network or AI providers, or of official sources.
        </p>
      </section>
      <section>
        <h2>15. Changes</h2>
        <p>
          When we change these terms, we publish the new version with its date. We email each organisation's
          owners at least 30 days before a new version takes effect, unless the law or the service's protection
          needs it sooner. Using keys or connected apps after that counts as accepting it. The console still
          asks you to accept it at your next sign-in. If you don't accept it, you can close your account.
        </p>
      </section>
      <section>
        <h2>16. Law and disputes</h2>
        <p>
          Tell us about a dispute first, and give us 30 days to settle it with you. Either of us may still ask a
          court for an urgent order. These terms are governed by the laws of the State of Delaware, United States,
          and the courts of the State of Delaware have exclusive jurisdiction.
        </p>
        <p>
          To the extent the law allows, each of us may bring claims only on our own behalf, not as part of a class
          or group action, and each of us gives up the right to a jury trial.
        </p>
      </section>
      <section>
        <h2>17. Which terms come first</h2>
        <p>
          If these documents disagree, a signed order comes first, then the{" "}
          <Link to="/plan-terms">paid plan terms</Link> for billing, then these terms, then the acceptable use
          policy. If a court finds part of a term invalid, the rest stays in force. Nothing in these terms takes
          away rights the law gives you that cannot be given up by contract, including under the consumer law of
          the country where you live.
        </p>
      </section>
      <section>
        <h2>Contact</h2>
        <p>
          Questions and legal notices about these terms: <Email address={LEGAL_EMAIL} />, or by post to{" "}
          {OPERATOR}, {ADDRESS}.
        </p>
      </section>
    </div>
  );
}

export function PlanTerms() {
  return (
    <div className="page legal">
      <PageTitle label="PLANS" title="Paid plan terms.">
        What you agree to when your organisation buys Pro, Small team or Team. They add to the{" "}
        <Link to={newPath("/terms")}>terms of service</Link>.
      </PageTitle>
      <Status version={PLAN_TERMS_VERSION} effect="In effect for organisations that buy a plan." />
      <section>
        <h2>What you pay for</h2>
        <p>
          A plan pays for the service: the infrastructure, computing and AI behind the API, MCP server, console
          and assistant. It does not buy the law, which stays free for everyone to read and search on this
          website. The free pilot ends for your organisation when it buys a plan.
        </p>
      </section>
      <section>
        <h2>Who can buy a plan</h2>
        <p>
          Paid plans are for use in a business, profession, public body or other organisation. By buying one you
          confirm that you are not buying it mainly for personal or household use, and that you have authority to
          bind the organisation.
        </p>
      </section>
      <section>
        <h2>What you can claim from us</h2>
        <p>
          The services give general legal information, not legal advice. The{" "}
          <Link to={newPath("/terms")}>terms of service</Link>, sections 10 and 11, limit what you can claim from us. Please
          read them before you buy.
        </p>
      </section>
      <section>
        <h2>Who you buy from and who takes the payment</h2>
        <p>
          {OPERATOR} sells you the plan, provides the service and is responsible for it.
        </p>
        <p>
          When you pay online, Sold through Link, LLC ("Link"), a Stripe company, is the merchant of record. It
          charges you, sends your receipts and handles payment disputes. Your bank statement shows LINK.COM*
          OPENALVARY or similar. <a href="https://link.com/terms">Link's terms</a> also apply to the payment; these
          terms apply to your plan.
        </p>
        <p>
          When you pay for a year of Team by invoice, you pay {OPERATOR}, and Stripe sends the invoice for us.
        </p>
      </section>
      <section>
        <h2>Price and tax</h2>
        <p>
          You pay the price shown when you agree, in US dollars, in advance for each month or year. Prices don't
          include tax. Any VAT, GST or sales tax due for your billing address is added and shown before you
          pay, or on the invoice. At
          checkout you may be able to pay in your own currency instead. The exchange rate is set at each payment and
          includes a markup, so the amount can change at each renewal.
        </p>
      </section>
      <section>
        <h2>Renewal and cancelling</h2>
        <p>
          A plan renews each month or year, at the same price, until you cancel. An owner can cancel at any time
          in the console, under Plan and limits. You keep the plan to the end of the period you paid for; then
          your organisation moves to Starter and its limits. If you paid online, you can also cancel in your Link
          account. Deleting your Link account cancels the plan too.
        </p>
        <p>
          We email you at least 30 days before a price changes. The new price applies from your next renewal
          after that, and you can cancel first.
        </p>
      </section>
      <section>
        <h2>Changing plan</h2>
        <p>
          A move to a larger plan, or from monthly to yearly, starts at once. We take the price of the days left on
          your current plan off the new one, and you pay the difference. If those days are worth more than the new
          plan's first payment, the rest pays for your next renewals. It isn't paid out in cash, and if you cancel, it
          stays on your account for a future plan.
        </p>
        <p>
          A move to a smaller plan, or from yearly to monthly on the same plan, starts when the period you paid
          for ends.
        </p>
      </section>
      <section>
        <h2>Limits and AI usage</h2>
        <p>
          Each plan's limits are on the <Link to="/pricing">pricing page</Link>. When you reach one, the service
          pauses or refuses the request; we never charge extra for use. AI usage starts again on the first of each
          month, and what is left does not carry over.
        </p>
      </section>
      <section>
        <h2>Refunds</h2>
        <p>
          We don't refund part of a period, except where the law gives you that right. If you were charged by
          mistake or twice, tell us within 14 days and we will refund it. If we end your plan without you having
          broken the terms, we refund the time you had left.
        </p>
        <p>
          If you paid online, you can also ask Link for a refund. Where{" "}
          <a href="https://support.link.com/questions/sold-through-link-refunds">Link's refund policy</a> gives you
          more than ours, Link's applies.
        </p>
      </section>
      <section>
        <h2>Payments that fail, and invoices</h2>
        <p>
          If a card payment fails, Stripe tries again over the next week. If it still fails,
          the plan ends and your organisation moves to Starter. An invoice for a year of Team is due
          within 14 days. The plan starts when it is paid and runs for a full year from then. If the invoice for a renewal is still unpaid 7
          days after it was due, the plan ends and your organisation moves to Starter.
        </p>
      </section>
      <section>
        <h2>Questions about a payment</h2>
        <p>
          Write to <Email address="hello@ruhu.ai" /> about any charge, and please do so before disputing it with
          your bank. For a payment made online, <a href="https://support.link.com/topics/sold-through-link">Link's
          support</a> can help too. The <Link to={newPath("/privacy")}>privacy notice</Link> says what Stripe receives.
        </p>
      </section>
    </div>
  );
}

export function AcceptableUse() {
  return (
    <div className="page legal">
      <PageTitle label="ACCEPTABLE USE" title="Acceptable use policy.">
        What you may not do with OpenAlvary's developer services. It is part of the terms of service.
      </PageTitle>
      <Status version={NEW_VERSION} path="/acceptable-use" />
      <section>
        <h2>Use the services as they are offered</h2>
        <ul>
          <li>Stay within your organisation's limits. Don't spread requests across accounts, organisations or keys to get around them.</li>
          <li>Don't share keys outside your organisation, resell or pass on access to the API or MCP, or let others use your account.</li>
          <li>Don't probe, scan or test the services' security without our written agreement. Report what you find to us instead.</li>
          <li>Don't disrupt the services, overload them, or interfere with other people's use.</li>
          <li>Don't scrape the website to get around the API's access and limits.</li>
        </ul>
      </section>
      <section>
        <h2>Respect the corpus and the people in it</h2>
        <ul>
          <li>Follow each record's rights status and conditions, including attribution.</li>
          <li>Don't present OpenAlvary's records as official publications, or remove notices that say where a text comes from.</li>
          <li>Don't use the services to identify, profile or target individuals named in legal texts.</li>
          <li>Don't send us confidential client or case information in access requests or support messages.</li>
        </ul>
      </section>
      <section>
        <h2>Searches and requests</h2>
        <p>
          Searches and requests are used only to answer them and are not kept. We count that a search happened
          and whether it found anything, never its words. Send only what a search needs, and leave out names or
          other details that identify a client.
        </p>
      </section>
      <section>
        <h2>Serving your own users</h2>
        <p>
          You may use the services in apps you offer to others and show your users the records and texts your
          organisation is entitled to, within each record's rights status and conditions, including
          attribution. Don't give your users your keys, or resell the API or MCP itself as a service.
        </p>
      </section>
      <section>
        <h2>Law check</h2>
        <p>
          Law check (at open.alvary.ai/agents/ and open.alvary.ai/agents/mcp) is OpenAlvary's own public
          service. It offers read-only tools (catalogue search, citation resolution, passage retrieval,
          section reading, and quote checking with signed receipts, for one quote or a few at once) over OpenAlvary's published Law check
          record list without requiring a developer key, subject to per-visitor and service limits. Do not
          send developer API keys or Authorization headers to Law check's public endpoint.
        </p>
      </section>
      <section>
        <h2>Keeping copies</h2>
        <p>
          You may keep copies of the records and texts your organisation is entitled to, and index them for
          search, in your own services or for your users, within each record's rights status and conditions.
          Keep your copies current: apply the withdrawals and corrections the change feed announces within 7
          days of their publication, and stop showing a withdrawn text from then on.
        </p>
      </section>
      <section>
        <h2>Lawful use</h2>
        <p>
          Use the services lawfully. This policy doesn't limit lawful reuse of data already published under an
          open licence: its licence governs that reuse.
        </p>
      </section>
      <section>
        <h2>If this policy is broken</h2>
        <p>
          We may limit, suspend or end access, keys or connections, as the terms of service describe. Tell us
          about misuse at <Email address={LEGAL_EMAIL} />.
        </p>
      </section>
    </div>
  );
}

export function Privacy() {
  return (
    <div className="page legal">
      <PageTitle label="PRIVACY" title="Privacy notice.">
        What OpenAlvary collects, why, for how long, and your choices. Reading the website needs no account and
        sets no tracking.
      </PageTitle>
      <Status version={NEW_VERSION} path="/privacy" />
      <section>
        <h2>Who is responsible</h2>
        <p>
          {OPERATOR} operates OpenAlvary and decides how personal information is used for it. Write to us
          about privacy at <Email address={PRIVACY_EMAIL} />, or by post to {OPERATOR}, {ADDRESS}.
        </p>
      </section>
      <section id="reading-the-website">
        <h2>Reading the website</h2>
        <p>
          Your browser requests pages, fonts and data from this site; search terms go to our server to find
          matching records, only to answer that search. We set no cookies on the website and use no advertising.
          We count how the website is used as daily totals: pages opened, searches and whether they found
          anything, records opened and files downloaded, by country, type of device and the website a visitor
          came from. These totals hold no address, no searched words and nothing else about any one visit.
          They also count how often a citation is copied. To
          estimate how many different people visit each day, we pass your network address and type of browser
          through a one-way calculation with a code that changes every day. We don't keep the result or the
          address, and we delete the code the next day, leaving only the day's number. Our hosting processes
          connection information such as IP addresses to deliver pages,
          limit abuse and keep operational logs for up to 30 days. Those logs never hold what you search for:
          a request whose address carries a search, or anything else after a question mark, is left out of
          them. Our pages also ask your browser to tell other sites at most that you came from OpenAlvary,
          never which page or search. Please don't put personal or confidential information in searches.
        </p>
        <p>
          If you report a problem with a record, we keep the reason you pick and, if you chose a part of the
          text, the words and where they are. Those words must come from the law's text, so a report can't
          carry anything you type. If you choose the law that changed a record, we keep which record you chose.
          To limit how many reports one network can send, we pass your network address through a one-way
          calculation that changes every day, keep the result until the next day, then delete it. We keep
          nothing else about you with a report.
        </p>
      </section>
      <section>
        <h2>Law check</h2>
        <p>
          When you use Law check at open.alvary.ai/agents/, any AI provider key you enter stays in your
          browser's storage and is sent only to the AI provider you choose; OpenAlvary never receives it.
          If you choose Gemini Nano on this computer, in Chrome on a desktop computer, the answer is written
          by a model that runs in your own browser, and your question is not sent to Google or to any AI
          provider (Chrome downloads the model from Google once, under Google's terms).
        </p>
        <p>
          On a computer that cannot run Gemini Nano, Law check's example questions can be answered by Gemini in
          Google's cloud, through OpenAlvary's free Firebase project, if you choose that for an example. Only
          the example question and the published law it quotes are sent to Google, under the terms of Google's
          free service, which let Google use them to improve its products. Before such a request, Google's
          reCAPTCHA checks that it comes from this page; reCAPTCHA is subject to Google's Privacy Policy and Terms
          of Service. This is not offered in the European Economic Area, the United Kingdom or Switzerland: to
          decide, the page asks our server, which reads the country your request comes from and does not store
          it. Questions you type are never sent this way.
        </p>
        <p>
          To find and check the law, Ask AI sends OpenAlvary the words of your question, or search words the
          AI model draws from it, and each quotation in the answer with its citation. A quote check you make
          yourself sends the citation, quoted words, and any optional reading sentence. We use these solely to
          answer that search or check; we do not log or store your questions, search words, claims, quotes,
          readings, or receipts on our servers. To limit abuse, we log for each call which tool it used, its
          outcome, its size and how long it took, with a code for your network that changes every day; we
          keep these logs for 30 days, and they never hold your words. Verified receipts are kept only in your
          browser tab's session storage and are cleared when you close the tab.
        </p>
      </section>
      <section id="ask">
        <h2>Ask</h2>
        <p>
          Ask, our research assistant, is for people with an account and uses models made by OpenAI. When you
          send a message, we send OpenAI your question, the last few messages of the same conversation and
          passages from published laws, to find the law and write the answer. We don't add your name, email
          address or organisation. Please leave names and private details out of what you ask.
        </p>
        <p>
          We don't keep your questions or the answers, and we don't use them to train anything. The conversation
          stays in your browser tab and goes when you close it. OpenAI doesn't use them to train its
          models unless a customer opts in, which we have not. It keeps records to detect abuse for up to 30
          days, or longer if the law requires it.
        </p>
        <p>
          We keep, for each person and organisation, how many messages were answered each day and what they cost
          us, to apply your plan's monthly AI usage. An organisation's owners and admins can see how much of
          it each member used, never what anyone asked.
        </p>
      </section>
      <section>
        <h2>Developer accounts</h2>
        <p>If you create an account for the API or MCP, we process:</p>
        <ul>
          <li>your email address, name and how you sign in (Google or an email code), to identify you and keep your account secure;</li>
          <li>your organisations, roles and invitations, and the access requests you make, to run access;</li>
          <li>
            what best describes you and the country you mainly work in, if you choose to say (for example legal
            aid organisation, Nigeria), to understand who OpenAlvary serves and to report it as totals, never by
            name;
          </li>
          <li>the versions of these documents you accepted, and when;</li>
          <li>the names and dates of your keys and connected apps (never a key's secret, which we store only as a keyed hash);</li>
          <li>daily totals of requests and data per key or app, with refusals and their reasons (never the content of your queries), to apply limits and show you your usage;</li>
          <li>
            what you send the API and MCP (search words, citations, the records you ask for), only to answer
            that request. We don't keep it: the API and MCP keep no request logs, and an error never records it;
          </li>
          <li>an audit log of access changes, with a truncated network address and browser family, to protect your organisation;</li>
          <li>a session cookie for the console only, to keep you signed in;</li>
          <li>
            if you create monitors: their names and what they follow (countries, records, kinds of change,
            keywords), their matches and which you have read, and your digest settings (time zone, time, day),
            to send you what you asked for. What you follow can show what you are working on: we keep it out of
            logs and analytics, never use it to train anything, and only you (or your organisation, for a monitor
            you share) can see it. The copy of your data you can download includes your own monitors, and the copy
            an owner can download includes the organisation's shared ones;
          </li>
          <li>
            if you buy a plan: the billing email, the plan, its price and dates, and whether it is paid, to give
            your organisation what it paid for. Stripe collects the card and billing details on its own pages; we
            never see or store card numbers.
          </li>
        </ul>
        <p>
          We use this to provide the services, keep them secure, apply limits and send you necessary notices,
          such as access decisions, changes to these documents and security alerts. We don't sell it or use it
          for advertising.
        </p>
      </section>
      <section>
        <h2>Who processes it for us</h2>
        <ul>
          <li>Auth0, by Okta, runs sign-in and second factors, in its European Union region.</li>
          <li>Google Cloud hosts the services and their database in Belgium (europe-west1).</li>
          <li>
            Resend sends our emails, including sign-in codes, from Ireland, and keeps its records of those emails
            in the United States.
          </li>
          <li>OpenAI, a United States company, provides the models that find the law and write the answers in Ask.</li>
          <li>
            Stripe sends our invoices and works out their tax, in the United States and other countries. When you
            pay online, Stripe is the merchant of record, through its company Link. It then decides for itself how
            to use your payment and billing details, under its own privacy policy: to take the payment, send
            receipts, handle support, refunds and tax, prevent fraud and meet the law.
          </li>
        </ul>
        <p>
          Except where Stripe acts for itself, as described above, they act on our instructions under contracts that protect your information, including where it is held
          outside your country.
        </p>
      </section>
      <section>
        <h2>How long we keep it</h2>
        <ul>
          <li>Your profile and sign-in methods: while your account exists, removed 30 days after you delete it.</li>
          <li>Console sessions and sign-in attempts: 30 days.</li>
          <li>Organisations, memberships and invitations: while the organisation exists.</li>
          <li>Access requests and decisions: while the organisation exists and two years after.</li>
          <li>Key and app records: one year after they are revoked.</li>
          <li>Usage totals, including AI usage, and the audit log: two years.</li>
          <li>
            Monitors and their filters: while the monitor exists, removed at once when you delete it. Matches: 400
            days. Records of digests sent: 30 days.
          </li>
          <li>
            Agreements to buy a plan (who agreed, their email address, the plan, price and terms): while the plan
            runs and six years after, to answer a claim about it.
          </li>
          <li>
            Payments: we remove the billing email when the organisation is deleted. Stripe keeps payment and invoice
            records for as long as the law requires.
          </li>
          <li>Website totals: kept, since they hold nothing about any one person.</li>
          <li>Reports of a problem with a record: 90 days after a reviewer closes them.</li>
          <li>Backups: 35 days.</li>
        </ul>
      </section>
      <section>
        <h2>Your choices and rights</h2>
        <p>
          You can see and change your details in the console, export what we hold about you, and delete your
          account there. Every digest email has a link that stops it in one click. You can also ask us to access, correct or delete your information, or object to how we
          use it, by writing to <Email address={PRIVACY_EMAIL} />; you may complain to your data protection
          authority. Depending on where you live, these rights come from laws such as the EU and UK General Data
          Protection Regulation, Nigeria's Data Protection Act 2023, Kenya's Data Protection Act 2019 and South
          Africa's Protection of Personal Information Act.
        </p>
      </section>
      <section>
        <h2>Changes</h2>
        <p>
          When this notice changes, we publish the new version with its date and ask account holders to review it
          at their next sign-in.
        </p>
      </section>
    </div>
  );
}
