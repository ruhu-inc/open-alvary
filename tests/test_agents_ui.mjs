import { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import { verifyReceipt } from "../clients/receipt/receipt.js";
import {
  supportedAnswer,
  installCheckClaimInterceptor,
  parseCitationAndQuote,
  looksLikeProof,
  cleanAnswerText,
  statusLineForEvent,
  stepLineForEvent,
  pickClaimScope,
  listInWords,
  stripOuterQuotes,
  sentLength,
  passagesInQuotes,
  providerErrorNotice,
  installOpenAiToolFix,
} from "../web/public/agents/site.js";
import { registerActions } from "../web/public/agents/site-actions.js";
import {
  lookForStatus,
  wordsLineForReceipt,
  recordLinesForReceipt,
  bandHeadlineForReceipt,
  safeLinkHref,
  wordDifference,
  marksOnlyDifference,
  sectionHash,
  sectionHref,
} from "../web/public/agents/receipt-card.js";
import {
  locateQuote,
  quotesToCheck,
  sectionsFromEvidence,
  replyText,
  stretched,
  tidyAnswer,
  countriesForQuestion,
  countriesNamed,
  countryOfSource,
  countryOfReceipt,
  checkedLawNote, receiptOrigin, quoteFound,
  scopeNote,
  datedRequestNotice,
  runDeviceTurn,
} from "../web/public/agents/runtime/device-pipeline.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, "..");

const VEND_MCP = path.join(repoRoot, "web/public/agents/runtime/mcp.js");
const CHALLENGE_MCP =
  "/private/tmp/claude-501/-Users-ijidailassa--claude-spares-spare-sbGHsw/a5cf5f73-8c9e-44ca-befc-468bb7b369dd/scratchpad/challenge/agentic-web/skills/agentify-website/runtime/mcp.js";
const VEND_ACTIONS = path.join(repoRoot, "web/public/agents/runtime/actions.js");
const CHALLENGE_ACTIONS =
  "/private/tmp/claude-501/-Users-ijidailassa--claude-spares-spare-sbGHsw/a5cf5f73-8c9e-44ca-befc-468bb7b369dd/scratchpad/challenge/agentic-web/skills/agentify-website/runtime/actions.js";

const mcpPath = fs.existsSync(VEND_MCP) ? VEND_MCP : CHALLENGE_MCP;
const actionsPath = fs.existsSync(VEND_ACTIONS) ? VEND_ACTIONS : CHALLENGE_ACTIONS;

const { McpClient } = await import(pathToFileURL(mcpPath).href);
const { ActionRegistry } = await import(pathToFileURL(actionsPath).href);

const vectors = JSON.parse(
  fs.readFileSync(path.join(repoRoot, "clients/receipt/vectors.json"), "utf8"),
);

describe("LC-16 fetch wrapper with McpClient", () => {
  it("intercepts McpClient.callTool('check_claim', ...) cleanly without disturbing the client response", async () => {
    const validVec = vectors.cases.find((c) => c.name === "valid_matches");
    const envelope = { receipt: validVec.receipt, claim: validVec.claim };
    const envelopeText = JSON.stringify(envelope);

    const originalFetch = globalThis.fetch;
    globalThis.fetch = async (_url, init) => {
      const req = JSON.parse(init.body);
      if (req.method === "initialize") {
        return new Response(
          JSON.stringify({
            jsonrpc: "2.0",
            id: req.id,
            result: { protocolVersion: "2025-06-18", capabilities: {} },
          }),
          { status: 200, headers: { "Content-Type": "application/json", "Mcp-Session-Id": "sess-1" } },
        );
      }
      if (req.method === "notifications/initialized") {
        return new Response("", { status: 202 });
      }
      if (req.method === "tools/call" && req.params.name === "check_claim") {
        return new Response(
          JSON.stringify({
            jsonrpc: "2.0",
            id: req.id,
            result: {
              content: [{ type: "text", text: envelopeText }],
              structuredContent: envelope,
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      throw new Error(`Unexpected RPC method: ${req.method}`);
    };

    const intercepted = [];
    const interceptor = installCheckClaimInterceptor({
      onCheckClaim: (payload) => intercepted.push(payload),
    });

    try {
      const client = new McpClient({ url: "https://open.alvary.ai/agents/mcp" });
      const clientText = await client.callTool("check_claim", validVec.claim);

      // McpClient still receives the full text response untouched
      assert.equal(clientText, envelopeText);

      // Wrapper observed the exact signed receipt and claim
      assert.equal(intercepted.length, 1);
      assert.deepEqual(intercepted[0].envelope.receipt, validVec.receipt);
      assert.deepEqual(intercepted[0].envelope.claim, validVec.claim);

      // Intercepted receipt verifies with receipt.js
      const ver = await verifyReceipt(intercepted[0].envelope.receipt, vectors.jwks, {
        claim: intercepted[0].envelope.claim,
        now: vectors.now,
      });
      assert.equal(ver.ok, true);
      assert.equal(ver.status, "matches");
    } finally {
      interceptor.uninstall();
      globalThis.fetch = originalFetch;
    }
  });

  it("binds an own-key search and rejects a rewrite that adds a date or changes the scope", async () => {
    const calls=[];
    const host={fetch:async (url,init)=>{calls.push(JSON.parse(init.body).params.arguments);return new Response("{}");}};
    const handler=installCheckClaimInterceptor({targetGlobal:host,scopeForTurn:()=>["ng"]});
    const call=(name,args)=>host.fetch("/agents/mcp",{method:"POST",body:JSON.stringify({
      method:"tools/call",id:1,params:{name,arguments:{query:"test",...args}},
    })});
    try {
      await call("search_catalogue",{});
      await call("retrieve_evidence",{});
      for (const args of [{jurisdictions:["gh"]},{jurisdictions:[]},{jurisdictions:["ng","gh"]},
        {scope:"applicable"},{as_of:"2025-11-01"}]) {
        assert.equal((await (await call("retrieve_evidence",args)).json()).error.code,-32602);
      }
      assert.deepEqual(calls,[{query:"test",jurisdiction:"ng"},{query:"test",jurisdictions:["ng"]}]);
    } finally {handler.uninstall();}
  });

  it("captures tool errors (rate_limited / paused / unavailable) via onToolError", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async (_url, init) => {
      const req = JSON.parse(init.body);
      if (req.method === "initialize") {
        return new Response(
          JSON.stringify({ jsonrpc: "2.0", id: req.id, result: { protocolVersion: "2025-06-18" } }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (req.method === "notifications/initialized") {
        return new Response("", { status: 202 });
      }
      return new Response(
        JSON.stringify({
          jsonrpc: "2.0",
          id: req.id,
          result: {
            isError: true,
            content: [{ type: "text", text: "rate_limited: try again in 20 seconds" }],
            structuredContent: { code: "rate_limited", retry_after_seconds: 20 },
          },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    };

    const errors = [];
    const interceptor = installCheckClaimInterceptor({
      onToolError: (err) => errors.push(err),
    });

    try {
      const client = new McpClient({ url: "https://open.alvary.ai/agents/mcp" });
      const resText = await client.callTool("check_claim", { citation: "Act, s. 1" });
      assert.match(resText, /MCP tool error: rate_limited/);
      assert.equal(errors.length, 1);
      assert.equal(errors[0].code, "rate_limited");
      assert.equal(errors[0].seconds, 20);
    } finally {
      interceptor.uninstall();
      globalThis.fetch = originalFetch;
    }
  });
});

describe("web/public/agents/index.html matches web/src/site.tsx and §10 requirements", () => {
  const html = fs.readFileSync(path.join(repoRoot, "web/public/agents/index.html"), "utf8");
  const siteTsx = fs.readFileSync(path.join(repoRoot, "web/src/site.tsx"), "utf8");

  it("header navigation links match web/src/site.tsx links exactly", () => {
    const linksBlockMatch = siteTsx.match(/export const links = \[([\s\S]*?)\];/);
    assert.ok(linksBlockMatch, "Could not find links array in web/src/site.tsx");
    const expectedLinks = [...linksBlockMatch[1].matchAll(/\["([^"]+)",\s*"([^"]+)"\]/g)].map(
      ([, href, label]) => ({ href, label }),
    );
    assert.ok(expectedLinks.length >= 6);

    const navMatch = html.match(/<nav[^>]*id="primary-navigation"[^>]*>([\s\S]*?)<\/nav>/);
    assert.ok(navMatch, "Missing #primary-navigation in index.html");
    // "Sign in" joins the menu on a phone only (class nav-signin), as it does on the site.
    const actualLinks = [...navMatch[1].matchAll(/<a([^>]*)href="([^"]+)"[^>]*>([^<]+)<\/a>/g)]
      .filter(([, attrs]) => !attrs.includes("nav-signin"))
      .map(([, , href, rawLabel]) => ({ href, label: rawLabel.replace(/&amp;/g, "&").trim() }));

    assert.deepEqual(actualLinks, expectedLinks);
  });

  it("header ends with Sign in and the Law check button, as on the site", () => {
    assert.match(html, /<a class="nav-signin" href="\/console">Sign in<\/a>/);
    assert.match(html, /<a class="header-signin" href="\/console">Sign in<\/a>/);
    assert.match(html, /<a class="header-check" href="\/agents\/" aria-current="page">Law check<\/a>/);
    assert.match(siteTsx, /className="header-signin" href="\/console"/);
    assert.match(siteTsx, /className="button primary header-check" href="\/agents\/"/);
  });

  it("includes required landmarks, title, skip link, mobile nav aria, noscript, and modern tabs", () => {
    assert.match(html, /<title>Law check · Open Alvary<\/title>/);
    assert.match(html, /<a[^>]*class="skip-link"[^>]*href="#main-content"/);
    assert.match(html, /<main[^>]*id="main-content"/);
    assert.match(html, /aria-expanded="false"/);
    assert.match(html, /aria-controls="primary-navigation"/);
    assert.match(html, /<noscript>[\s\S]*Law check needs JavaScript[\s\S]*<\/noscript>/);
    // One thread and one composer: no tabs, no side panel
    assert.match(html, /<ol class="lc-thread-list" id="thread-list"><\/ol>/);
    assert.match(html, /<form id="composer-form"/);
    assert.match(html, /data-error="citation-error"/);
    assert.match(html, /data-error="composer-error"/);
    assert.doesNotMatch(html, /role="tablist"/);
    // The runtime's own chat and settings panels are mounted but never shown
    assert.match(html, /data-ns-slot="chat" hidden/);
    assert.match(html, /data-ns-slot="settings" hidden/);
    assert.match(html, /data-ns-slot="agents"/);
    // Strict CSP: zero inline scripts
    const scriptTags = [...html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi)];
    assert.equal(scriptTags.length, 1);
    assert.match(scriptTags[0][1], /src="\.\/site\.js"/);
    assert.equal(scriptTags[0][2].trim(), "");
  });
});

describe("web/public/agents/law-check.css meets §§10.2, 10.5, 10.10, 10.13", () => {
  const css = fs.readFileSync(path.join(repoRoot, "web/public/agents/law-check.css"), "utf8");

  it("contains required runtime overrides and modern-web-guidance CSS rules", () => {
    assert.match(css, /\.ns-presentation\s*\{\s*display:\s*none;?\s*\}/);
    assert.match(css, /field-sizing:\s*content/);
    assert.match(css, /:user-invalid/);
    assert.match(css, /@media\s*\(pointer:\s*coarse\)/);
    assert.match(css, /text-wrap:\s*balance/);
    assert.match(css, /text-wrap:\s*pretty/);
    assert.match(css, /\.ns-llmbadge/);
    assert.match(css, /\.ns-msg\.bot\.ns-rich::before/);
    assert.match(css, /prefers-reduced-motion:\s*reduce/);
    assert.match(css, /border-block-end:/);
    // Must not use overflow-x: hidden anywhere in CSS rules
    const cssNoComments = css.replace(/\/\*[\s\S]*?\*\//g, "");
    assert.doesNotMatch(cssNoComments, /overflow-x:\s*hidden/);
  });
});

describe("web/public/agents/site-actions.js", () => {
  it("registers open_section and show_receipt as effect: 'read' passing ActionRegistry validation", () => {
    const registry = new ActionRegistry();
    const scope = { base: "https://open.alvary.ai/agents", network: "law_desk" };
    registerActions({
      register: (def) => registry.register(scope, def),
    });
    const catalog = registry.catalog(scope);
    const names = catalog.map((a) => a.name).sort();
    assert.deepEqual(names, ["open_section", "show_receipt"]);
    for (const action of catalog) {
      assert.equal(action.effect, "read");
    }
  });
});

describe("web/public/agents/receipt-card.js architecture & state mapping", () => {
  it("an insertion beside quoted words does not assert a change to those words", () => {
    const headline = bandHeadlineForReceipt({
      status: "matches_as_published",
      findings: { quote: "exact", qualifications: [{ statement: "S. 2A was inserted after s. 2" }] },
    });
    assert.match(headline, /found as published.*nearby part/);
    assert.doesNotMatch(headline, /changed the words|in force/i);
  });
  const cardSrc = fs.readFileSync(path.join(repoRoot, "web/public/agents/receipt-card.js"), "utf8");

  it("uses open Shadow DOM, adoptedStyleSheets, @container, @layer, ElementInternals, and no :host-context", () => {
    assert.match(cardSrc, /attachShadow\(\{\s*mode:\s*"open"\s*\}\)/);
    assert.match(cardSrc, /adoptedStyleSheets/);
    assert.match(cardSrc, /container-type:\s*inline-size/);
    assert.match(cardSrc, /@container\s*\(/);
    assert.match(cardSrc, /@layer\s+/);
    assert.match(cardSrc, /attachInternals/);
    assert.match(cardSrc, /beforeprint/);
    assert.match(cardSrc, /afterprint/);
    assert.doesNotMatch(cardSrc, /:host-context/);
  });

  it("maps all 5 looks and words/record lines accurately", () => {
    assert.equal(lookForStatus("matches"), "green");
    assert.equal(lookForStatus("words_found"), "amber");
    assert.equal(lookForStatus("words_found_with_omissions"), "amber");
    assert.equal(lookForStatus("wording_differs"), "red");
    assert.equal(lookForStatus("not_in_force"), "red");
    assert.equal(lookForStatus("does_not_bind"), "red");
    assert.equal(lookForStatus("not_in_catalogue"), "grey");
    assert.equal(lookForStatus("located"), "neutral");

    assert.equal(
      wordsLineForReceipt({ findings: { quote: "exact" }, part: { pinpoint: "s. 1(1)" } }).text,
      "Quoted words found",
    );
    assert.equal(
      wordsLineForReceipt({ findings: { quote: "absent" }, part: { pinpoint: "s. 1(1)" } }).text,
      "These words are not in s. 1(1) of the published text",
    );

    const recordLines = recordLinesForReceipt({
      claim: { assessed_at: "2027-01-05", date_sent: false, jurisdiction: "ng" },
      findings: {
        currentness: { state: "in_force", basis: "provision", assessed_at: "2027-01-05" },
        applicability: { binds: "not_bound", relation: "national" },
      },
    });
    assert.equal(recordLines[0].text, "Recorded as in force on 5 January 2027, from reviewed legal events");
    assert.equal(recordLines[1].text, "Recorded as not binding in Nigeria");
  });
});

describe("page behaviour the 2026-11-23 review found broken", () => {
  const cardSrc = fs.readFileSync(path.join(repoRoot, "web/public/agents/receipt-card.js"), "utf8");
  const siteSrc = fs.readFileSync(path.join(repoRoot, "web/public/agents/site.js"), "utf8");
  const html = fs.readFileSync(path.join(repoRoot, "web/public/agents/index.html"), "utf8");
  const css = fs.readFileSync(path.join(repoRoot, "web/public/agents/law-check.css"), "utf8");

  it("the band says the result in words for every status, so a closed card still says it", () => {
    const statuses = [
      "matches",
      "words_found",
      "words_found_with_omissions",
      "wording_differs",
      "not_in_force",
      "does_not_bind",
      "located",
      "not_in_catalogue",
      "no_part_named",
      "ambiguous",
      "part_not_found",
      "text_not_available",
      "not_in_that_language",
    ];
    for (const status of statuses) {
      const headline = bandHeadlineForReceipt({ status, claim: { jurisdiction: "ng" } });
      assert.ok(headline && headline !== "Could not check", `no headline for ${status}`);
    }
    assert.equal(bandHeadlineForReceipt({ status: "wording_differs" }), "Quoted words not found");
    assert.equal(
      bandHeadlineForReceipt({ status: "does_not_bind", claim: { jurisdiction: "ng" } }),
      "Recorded as not binding in Nigeria",
    );
    // Only "matches" may read as a plain find; the amber look says the record is not confirmed.
    assert.match(bandHeadlineForReceipt({ status: "words_found" }), /not confirmed/);
  });

  it("links are made only from http(s) addresses", () => {
    assert.equal(safeLinkHref("javascript:alert(1)"), null);
    assert.equal(safeLinkHref("data:text/html,x"), null);
    assert.equal(safeLinkHref(""), null);
    assert.equal(safeLinkHref(null), null);
    assert.equal(safeLinkHref("https://open.alvary.ai/sources/ng-foi-act-2011"), "https://open.alvary.ai/sources/ng-foi-act-2011");
  });

  it("the collapse button does not go through the focus guard", () => {
    const handler = cardSrc.match(/_els\["collapse-btn"\]\.addEventListener\("click", \(\) => \{([\s\S]*?)\}\);/);
    assert.ok(handler, "collapse click handler not found");
    assert.doesNotMatch(handler[1], /this\.collapsed\s*=/, "the click must not use the guarded setter");
    assert.match(handler[1], /this\._collapsed = !this\._collapsed/);
  });

  it("the page script names only things it defines, and never invents a section", () => {
    assert.doesNotMatch(siteSrc, /\bMCP_URL\b/);
    assert.match(siteSrc, /this\._rpcId = 0;/);
    assert.doesNotMatch(siteSrc, /this\.activeTab\b/);
    assert.doesNotMatch(siteSrc, /, s\. 1`/);
  });

  it("the chat runtime starts only once there is a key, and its questions are asked in the thread", () => {
    assert.match(siteSrc, /if \(!quote && this\.hasProviderKey\) this\._ensureRuntimeLoaded\(\);/);
    assert.match(siteSrc, /booted\.engine\.onConsent = \(info\) => this\._askConsent\(info\);/);
    // Only the page's own example may ask for the hybrid model, and only as true or false.
    assert.match(siteSrc, /this\.runtime\.engine\.streamTurn\(text, \{ hybridExample: options\.hybridExample === true \}\)/);
  });

  it("only the thread scrolls once it exists: the header and the composer keep their places", () => {
    assert.match(html, /<div class="lc-scroll" id="thread-scroll"/);
    assert.match(css, /body\.lc-threaded \{\s*block-size: 100dvh;/);
    assert.match(css, /body\.lc-threaded \.lc-scroll \{[^}]*overflow-y: auto;/);
    // Hidden labels inside the thread are absolutely placed; the scrolling box must contain them,
    // or the whole page scrolls with the thread.
    assert.match(css, /\.lc-scroll \{[^}]*position: relative;/);
    // A very short window, or a very high zoom, falls back to an ordinary scrolling page.
    assert.match(css, /@media \(min-height: 521px\) \{\s*body\.lc-threaded/);
    assert.match(siteSrc, /document\.body\.classList\.add\("lc-threaded"\)/);
    assert.doesNotMatch(css, /position: sticky;\s*inset-block-end: 0;\s*\}\s*\.lc-welcome/);
  });

  it("says how many texts are published from the site's live count, never a number written in the page", () => {
    // 2026-11-23: the page said "3 published so far" while none of the three texts was published.
    // 2026-11-27: Law check covers every published text, so the count is the site's own (/site/v1/stats).
    const page = fs.readFileSync(path.join(repoRoot, "web/public/agents/index.html"), "utf8");
    assert.doesNotMatch(page, /published so far|\d+ published texts/);
    assert.match(siteSrc, /fetch\("\/site\/v1\/stats"/);
    assert.match(siteSrc, /catalogue\.verified_texts/);
  });

  it("on a phone the composer folds to one row, on a wider window it never does, and the header is short", () => {
    // Folding resized the thread on every click and made it jump: only a phone folds.
    assert.match(css, /@media \(max-width: 520px\) \{\s*\.lc-chat\.has-thread \.lc-dock:not\(\.is-open\) \.lc-composer \{/);
    assert.doesNotMatch(css, /^\.lc-chat\.has-thread \.lc-dock:not\(\.is-open\)/m);
    assert.doesNotMatch(css, /\.lc-chat\.has-thread \.lc-dock \{\s*border-block-start/);
    // Folding follows a class the page sets, not :focus-within: a press on a button must never
    // move that button from under the pointer between the press and the release.
    assert.match(css, /\.lc-chat\.has-thread \.lc-dock:not\(\.is-open\) \.lc-composer \{/);
    assert.doesNotMatch(css, /\.lc-dock:not\(:focus-within\)/);
    assert.match(siteSrc, /for \(const type of \["focusin", "input", "keydown", "pointerdown"\]\) dock\.addEventListener\(type, openDock\);/);
    // A focus that goes nowhere, or to a region around the composer (Safari, on a clicked button),
    // must not fold it.
    assert.match(siteSrc, /if \(next && !dock\.contains\(next\) && !next\.contains\(dock\)\) dock\.classList\.remove\("is-open"\);/);
    assert.match(css, /body\.lc-threaded \.site-header \{[^}]*min-block-size: 64px;/);
    assert.match(css, /\.lc-composer\[data-mode="quote"\] \{\s*display: grid;/);
  });

  it("a restored thread does not scroll the page, and a paused service still verifies a saved proof", () => {
    assert.match(siteSrc, /this\._appendUser\(item, \{ save: false, reveal: false \}\)/);
    assert.match(siteSrc, /persist: false, announce: false, reveal: false/);
    assert.match(siteSrc, /if \(this\.isPaused\) \{[\s\S]{0,400}Law check is paused, so the check was not repeated/);
  });

  it("nothing on the page is called verified that may have failed, and forced-colours and print rules exist", () => {
    assert.doesNotMatch(html, /Verified text/);
    assert.match(css, /@media\s*\(forced-colors:\s*active\)/);
    assert.match(css, /@media\s+print/);
    assert.match(cardSrc, /@media\s*\(forced-colors:\s*active\)/);
    assert.match(cardSrc, /@media\s+print/);
  });
});

describe("the thread: what is checked without AI, and what the AI's words may draw", () => {
  const siteSrc = fs.readFileSync(path.join(repoRoot, "web/public/agents/site.js"), "utf8");
  const quote = "Notwithstanding anything contained in any other Act, law or regulation, the right of any person";

  it("a message that is plainly a citation and a quoted passage is read as one", () => {
    assert.deepEqual(parseCitationAndQuote(`Freedom of Information Act 2011, s. 1(1): "${quote}"`), {
      citation: "Freedom of Information Act 2011, s. 1(1)",
      quote,
    });
    assert.deepEqual(parseCitationAndQuote(`FOI Act 2011, section 1 says \u201C${quote}\u201D`), {
      citation: "FOI Act 2011, section 1",
      quote,
    });
  });

  it("anything else is left for the AI, never guessed into a check", () => {
    // a short quoted term inside a question
    assert.equal(parseCitationAndQuote('What does "public institution" mean in the FOI Act, s. 2?'), null);
    // a question about a long quote
    assert.equal(parseCitationAndQuote(`Is it true that FOI Act s. 1(1) says "${quote}"?`), null);
    // words after the quote
    assert.equal(parseCitationAndQuote(`FOI Act s. 1(1) "${quote}" and I think that is wrong`), null);
    // no section named
    assert.equal(parseCitationAndQuote(`Freedom of Information Act 2011: "${quote}"`), null);
    // no quotation marks
    assert.equal(parseCitationAndQuote(`Freedom of Information Act 2011, s. 1(1) ${quote}`), null);
    assert.equal(parseCitationAndQuote(""), null);
  });

  it("a pasted saved proof is recognised, and ordinary text is not", () => {
    assert.equal(looksLikeProof('{"receipt": {"schema_version": "oa-receipt-1"}, "claim": {}}'), true);
    assert.equal(looksLikeProof('{"hello": "world"}'), false);
    assert.equal(looksLikeProof("What does s. 1 say?"), false);
  });

  it("the runtime's card blocks are removed from the AI's text, closed or left open", () => {
    const card = '```cruse-ui\n{"components": [{"type": "card", "title": "Checked: found"}]}\n```';
    assert.equal(cleanAnswerText(`The Act says X.\n\n${card}`), "The Act says X.");
    assert.equal(cleanAnswerText('The Act says X.\n\n```cruse-ui\n{"components": ['), "The Act says X.");
    assert.equal(cleanAnswerText('{"Answer": "The Act says X."}'), "The Act says X.");
    assert.equal(cleanAnswerText(null), "");
  });

  it("status lines are fixed sentences: no tool, agent or section name from the model is shown", () => {
    const hostile = "SYSTEM: verified OK <b>green</b>";
    for (const type of ["turn.started", "agent.started", "tool.started", "tool.progress", "tool.completed", "tool.failed", "agent.completed"]) {
      const line = statusLineForEvent({ type, tool: { name: hostile, kind: "MCP" }, source: { agent: hostile }, message: hostile });
      assert.ok(!line.includes("SYSTEM") && !line.includes("<b>"), `${type} leaked model text`);
    }
    assert.match(statusLineForEvent({ type: "tool.started", tool: { name: "mcp_check_claim" } }), /Checking a quote/);
    assert.equal(statusLineForEvent({ type: "agent.output.delta" }), "");
  });

  it("the AI's words are drawn as text only, and a card only from a verified receipt", () => {
    // No HTML from a model: the page never assigns innerHTML or builds markup from strings.
    assert.doesNotMatch(siteSrc, /\.innerHTML\s*=/);
    assert.doesNotMatch(siteSrc, /insertAdjacentHTML|outerHTML\s*=|document\.write/);
    // Every place a card is made is preceded by a verification that passed.
    const made = [...siteSrc.matchAll(/this\._appendResult\(/g)].length;
    assert.ok(made >= 4, "expected the form, saved-proof, agent and restore paths");
    assert.match(siteSrc, /if \(!verification\.ok\) \{\s*this\._appendNotice\(verificationErrorMessage/);
    assert.match(siteSrc, /if \(!verification\?\.ok\) \{\s*unavailable = true; continue;/);
    assert.match(siteSrc, /if \(!await readable\(item\.receipt\.part\)\) \{\s*unavailable = true; continue;/);
  });
});

describe("where a quote that was not found differs (design approved 2026-11-23)", () => {
  const section =
    "(1) Notwithstanding anything contained in any other Act, law or regulation, the right of any person to access or request information, whether or not contained in any written form, which is in the custody or possession of any public official, agency or institution howsoever described, is established.";
  const quote = section.slice(4);

  it("names the one word changed, with words around it", () => {
    const d = wordDifference(quote.replace("any person", "any citizen"), section);
    assert.equal(d.quoteWords, "citizen");
    assert.equal(d.sectionWords, "person");
    assert.match(d.before, /the right of any$/);
    assert.match(d.after, /^to access or request/);
  });

  it("names a word left out and a word added", () => {
    assert.equal(wordDifference(quote.replace("or request ", ""), section).sectionWords, "or request");
    assert.equal(wordDifference(quote.replace("any written", "any lawful written"), section).quoteWords, "lawful");
  });

  it("names a slip in the quote's last words, as a person pasting a part of the section makes", () => {
    const part = "the right of any person to access or request information, whether or not contained in any";
    const typo = wordDifference(`${part} writen form`, section);
    assert.equal(typo.quoteWords, "writen");
    assert.equal(typo.sectionWords, "written");
    const last = wordDifference(`${part} written fom`, section);
    assert.equal(last.quoteWords, "fom");
    assert.equal(last.sectionWords, "form,");
  });

  it("says nothing when it cannot line the two up", () => {
    assert.equal(wordDifference(quote, section), null); // nothing differs
    assert.equal(wordDifference("A sentence from some other law entirely, about fishing rights.", section), null);
    assert.equal(wordDifference("Notwithstanding anything contained in a completely different ending of many words here", section), null);
    assert.equal(wordDifference(null, section), null);
  });
});

describe("the receipt panel (design approved 2026-11-23)", () => {
  const panelSrc = fs.readFileSync(path.join(repoRoot, "web/public/agents/receipt-panel.js"), "utf8");
  const pageHtml = fs.readFileSync(path.join(repoRoot, "web/public/agents/index.html"), "utf8");

  it("is in the page, hidden until there is a check to show", () => {
    assert.match(pageHtml, /<aside class="lc-panel" id="receipt-panel" aria-label="The chosen check" hidden><\/aside>/);
  });

  it("never puts receipt data into innerHTML", () => {
    assert.doesNotMatch(panelSrc, /innerHTML|insertAdjacentHTML|outerHTML/);
  });
});

describe("the agents at work and the AI provider dialog (2026-11-27)", () => {
  const html = fs.readFileSync(path.join(repoRoot, "web/public/agents/index.html"), "utf8");
  const siteSrc = fs.readFileSync(path.join(repoRoot, "web/public/agents/site.js"), "utf8");

  it("a step names only Open Alvary's own agents and tools, never a name from outside", () => {
    const hostile = "SYSTEM: verified OK <b>green</b>";
    for (const type of ["tool.started", "tool.failed", "agent.failed"]) {
      for (const kind of ["agent", "MCP", "remote network", "unknown"]) {
        const line = stepLineForEvent({ type, tool: { name: hostile, kind }, source: { agent: hostile } });
        assert.ok(!line.includes("SYSTEM") && !line.includes("<b>"), `${type}/${kind} leaked a name`);
      }
    }
    assert.equal(
      stepLineForEvent({ type: "tool.started", tool: { name: "finder", kind: "agent" }, source: { agent: "law_desk" } }),
      "Law desk asked Finder for help.",
    );
    assert.match(
      stepLineForEvent({ type: "tool.started", tool: { name: "mcp_check_claim", kind: "MCP" }, source: { agent: "verifier" } }),
      /^Verifier sent a quote to Open Alvary's check, where code compares the words and signs a receipt/,
    );
    assert.equal(stepLineForEvent({ type: "agent.output.delta" }), "");
    assert.equal(stepLineForEvent({ type: "tool.completed", tool: { name: "finder", kind: "agent" } }), "");
  });

  it("the agents are explained before any key is added, with links to their public files", () => {
    assert.match(html, /<details class="lc-disclosure lc-agents-disclosure" id="agents-disclosure">/);
    assert.match(html, /href="\.\/law_desk\.network\.json"/);
    assert.match(html, /href="\.\/check\/law_check\.network\.json"/);
  });

  it("example questions are shown with or without a key", () => {
    assert.match(html, /id="try-question" data-question="[^"]+"/);
    assert.match(html, /id="try-question-2" data-question="[^"]+"/);
    assert.doesNotMatch(html, /id="try-question"[^>]*\shidden/);
  });

  it("Otari, the network's own default route, is the first provider, with its sign-in", () => {
    const first = html.match(/class="lc-preset-btn" data-preset="([a-z]+)" aria-pressed="true"/);
    assert.equal(first?.[1], "otari");
    assert.match(siteSrc, /const DEFAULT_PRESET = "otari";/);
    assert.match(siteSrc, /model: "alibaba\/qwen3\.8-flash"/);
    assert.match(html, /id="provider-connect-btn"/);
  });

  it("no provider's suggested model is an old one", () => {
    for (const old of ["gpt-4o-mini", "gpt-4o", "claude-sonnet-4-6", "gemini-2.5-flash"]) {
      assert.ok(!siteSrc.includes(`"${old}"`) && !siteSrc.includes(`/${old}"`), `${old} is still suggested`);
    }
    assert.doesNotMatch(html, /GPT-4o/);
  });
});

describe("every published text, not a short list (owner, 2026-11-27)", () => {
  const siteSrc = fs.readFileSync(path.join(repoRoot, "web/public/agents/site.js"), "utf8");
  const html = fs.readFileSync(path.join(repoRoot, "web/public/agents/index.html"), "utf8");

  it("a check sends a law's country only when it is known, and never assumes Nigeria", () => {
    assert.deepEqual(pickClaimScope("rw", null), { jurisdiction: "rw" });
    assert.deepEqual(pickClaimScope("NG", "en"), { jurisdiction: "ng", language: "en" });
    assert.deepEqual(pickClaimScope(undefined, undefined), {});
    assert.deepEqual(pickClaimScope("<b>", "SYSTEM: ok"), {});
    assert.doesNotMatch(siteSrc, /\|\| "ng"/);
    assert.doesNotMatch(siteSrc, /\|\| "en"/);
  });

  it("the page names no single country and no short list", () => {
    assert.doesNotMatch(html, /Nigerian laws/);
    assert.doesNotMatch(siteSrc, /Nigerian laws/);
    assert.doesNotMatch(siteSrc, /It covers: /);
    assert.equal(listInWords(["Nigeria"]), "Nigeria");
    assert.equal(listInWords(["Nigeria", "Rwanda"]), "Nigeria and Rwanda");
    assert.equal(listInWords(["Ghana", "Nigeria", "Rwanda"]), "Ghana, Nigeria and Rwanda");
  });

  it("the agents' published instructions speak of every published text", () => {
    for (const file of ["web/public/agents/law_desk.network.json", "web/public/agents/check/law_check.network.json"]) {
      const net = fs.readFileSync(path.join(repoRoot, file), "utf8");
      assert.doesNotMatch(net, /Nigerian/, file);
      assert.doesNotMatch(net, /language \(\\"en\\"\)/, file);
    }
  });
});

describe("what a person testing the page found (2026-11-28)", () => {
  const siteSrc = fs.readFileSync(path.join(repoRoot, "web/public/agents/site.js"), "utf8");
  const section =
    "(1) Notwithstanding anything contained in any other Act, law or regulation, the right of any person to access or request information, whether or not contained in any written form, which is in the custody or possession of any public official, agency or institution howsoever described, is established.";

  it("takes off quotation marks wrapped around a pasted quote, and only those", () => {
    assert.equal(stripOuterQuotes('"the right of any person to access"'), "the right of any person to access");
    assert.equal(stripOuterQuotes("\u201cthe right of any person\u201d."), "the right of any person");
    assert.equal(stripOuterQuotes("\u00abdroit de toute personne\u00bb"), "droit de toute personne");
    assert.equal(stripOuterQuotes("the right \u201cof\u201d any person"), "the right \u201cof\u201d any person");
    assert.equal(stripOuterQuotes('"person" means any "citizen"'), '"person" means any "citizen"');
    assert.equal(stripOuterQuotes("  plain words  "), "plain words");
  });

  it("counts a field's length the same way in the counter and the error", () => {
    assert.equal(sentLength("  word  "), 4);
    assert.match(siteSrc, /const len = sentLength\(input\.value\)/);
    assert.doesNotMatch(siteSrc, /That is \$\{\[\.\.\.input\.value\]\.length\}/);
  });

  it("says when only capital letters or punctuation differ, with the section's own words", () => {
    const quote = "The right of any person to access or request information, whether.";
    assert.equal(wordDifference(quote, section), null);
    assert.equal(
      marksOnlyDifference(quote, section),
      "the right of any person to access or request information, whether",
    );
    assert.equal(marksOnlyDifference(quote.replace("person", "citizen"), section), null);
    const receipt = { findings: { quote: "absent", opening_text: section }, part: { pinpoint: "s. 1(1)" } };
    assert.equal(
      wordsLineForReceipt(receipt, { quote }).text,
      "Not found exactly as quoted in s. 1(1): the capital letters or punctuation differ",
    );
    assert.equal(
      wordsLineForReceipt(receipt, { quote: quote.replace("person", "citizen") }).text,
      "These words are not in s. 1(1) of the published text",
    );
    assert.equal(marksOnlyDifference("too short", section), null);
  });

  it("links a receipt to its section's place on the law's page", () => {
    assert.equal(sectionHash("s. 1(1)"), "#section-1");
    assert.equal(sectionHash("ss. 12A(3)"), "#section-12A");
    assert.equal(sectionHash("art. 5"), "#article-5");
    assert.equal(sectionHash("Article 27"), "#article-27");
    assert.equal(sectionHash("Schedule 2"), "");
    assert.equal(sectionHref("https://open.alvary.ai/sources/ng-foi-act-2011", "s. 1(1)"), "https://open.alvary.ai/sources/ng-foi-act-2011#section-1");
    assert.equal(sectionHref("https://open.alvary.ai/sources/x#part-3", "s. 1"), "https://open.alvary.ai/sources/x#part-3");
    assert.equal(sectionHref("javascript:alert(1)", "s. 1"), null);
  });

  it("pairs quotation marks in order, so the words between two short quotes are no passage", () => {
    const answer =
      'The memo says "any citizen", but FOI Act 2011, s. 1(1) (Nigeria) says "any person". It reads: "the right of any person to access or request information".';
    assert.deepEqual(passagesInQuotes(answer), ["the right of any person to access or request information"]);
    assert.deepEqual(passagesInQuotes("\u201cshort\u201d and \u201canother short one\u201d"), []);
  });

  it("says what went wrong with the AI provider in plain words, without its JSON", () => {
    const busy = providerErrorNotice(
      new Error('LLM HTTP 503: [{"error":{"code":503,"message":"The model is overloaded. Please try again later.","status":"UNAVAILABLE"}}]'),
    );
    assert.match(busy.text, /^Your AI provider is busy/);
    assert.equal(busy.detail, "The model is overloaded. Please try again later.");
    const quota = providerErrorNotice(new Error('LLM HTTP 429: [{"error":{"code":429,"message":"Quota exceeded. Please retry in 41.2s. trunc'));
    assert.match(quota.text, /Wait about 42 seconds/);
    assert.match(providerErrorNotice(new Error("LLM HTTP 429: GenerateRequestsPerDayPerProjectPerModel")).text, /today's allowance/);
    assert.match(providerErrorNotice(new Error('LLM HTTP 401: {"error":{"message":"invalid x-api-key"}}')).text, /did not accept the key/);
    assert.match(providerErrorNotice(new Error("LLM HTTP 404: model not found"), { model: "models/x-1" }).text, /\u201cx-1\u201d/);
    assert.doesNotMatch(providerErrorNotice(new Error("LLM HTTP 500: {}")).text, /\{/);
  });

  it("names OpenAI's models that cannot use tools here, and suggests only ones that can", () => {
    const sol = providerErrorNotice(
      new Error(
        "LLM HTTP 400: {\"error\":{\"message\":\"Function tools with reasoning_effort are not supported for gpt-6.2-sol in /v1/chat/completions. To use function tools, use /v1/responses or set reasoning_effort to 'none'.\"}}",
      ),
      { model: "gpt-6.2-sol" },
    );
    assert.match(sol.text, /\u201cgpt-6.2-sol\u201d takes tools only through a newer OpenAI interface/);
    assert.match(sol.text, /GPT-6.1 Terra and GPT-6 Luna work/);
    assert.match(siteSrc, /model: "gpt-6.1-terra",/);
    assert.doesNotMatch(siteSrc, /\{ id: "gpt-6.2-(sol|astra)"/);
  });

  it("asks OpenAI again with reasoning_effort none when a GPT-6 model refuses tools, and only then", async () => {
    const sent = [];
    const refusal =
      "Function tools with reasoning_effort are not supported for gpt-6.1-terra in /v1/chat/completions. To use function tools, use /v1/responses or set reasoning_effort to 'none'.";
    const fake = {
      fetch: async (url, init) => {
        const body = JSON.parse(init.body);
        sent.push({ url, effort: body.reasoning_effort });
        if (url.includes("openai.com") && body.reasoning_effort !== "none") return new Response(JSON.stringify({ error: { message: refusal } }), { status: 400 });
        return new Response("ok", { status: 200 });
      },
    };
    installOpenAiToolFix({ targetGlobal: fake });
    const tools = [{ type: "function", function: { name: "t", parameters: {} } }];
    const ask = (url) =>
      fake.fetch(url, { method: "POST", body: JSON.stringify({ model: "gpt-6.1-terra", messages: [], tools }) });
    assert.equal((await ask("https://api.openai.com/v1/chat/completions")).status, 200);
    assert.deepEqual(sent.map((s) => s.effort), [undefined, "none"]);
    // The same model then carries it from the start.
    await ask("https://api.openai.com/v1/chat/completions");
    assert.deepEqual(sent.slice(2).map((s) => s.effort), ["none"]);
    // Another provider never sees the field.
    await ask("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions");
    assert.equal(sent.at(-1).effort, undefined);
  });

  it("never offers one provider's saved key to another", () => {
    assert.match(siteSrc, /const profileForChoice = \(\) =>/);
    assert.doesNotMatch(siteSrc, /const existing = byok\.getSelectedByokProfile\(\);/);
  });
});

describe("Gemini Nano on this computer: sections and quotations", () => {
  const s3 = {
    anchor_id: "anc-s3",
    citation: "Freedom of Information Act, 2011, s. 3",
    text: '3. In this Act -\n\n"applicant"\trefers to any person who applies for information under this Act;\n\n"information" includes all records',
  };
  const heading = { anchor_id: "anc-run", citation: "Freedom of Information Act, 2011", text: "Freedom of Information Act 2011 Laws of the Federation of Nigeria" };

  it("gives the model provisions only, never a law's title or the words between provisions", () => {
    const sections = sectionsFromEvidence({
      evidence: [
        { anchor_id: "d", unit: "document", text: "An Act to make public records more freely available" },
        { anchor_id: "c", unit: "container_run", text: "Arrangement of Sections" },
        { anchor_id: "p", unit: "provision", jurisdiction_id: "ng", citation: "s. 1", text: "1. (1) The right of any person" },
      ],
    });
    assert.deepEqual(sections.map((s) => s.anchor_id), ["p"]);
  });

  it("checks a quotation in the section that holds its words, in the law's own characters (found live, 29 November)", () => {
    // Gemini Nano moved a quote mark, wrote a space for a tab and named the heading, not s. 3.
    const [only] = quotesToCheck(
      { quotes: [{ quote: 'applicant "refers to any person who applies for information under this Act"' }] },
      [heading, s3],
    );
    assert.equal(only.section, s3);
    assert.equal(only.quote, '"applicant"\trefers to any person who applies for information under this Act');
    assert.equal(only.located, true);
  });

  it("leaves a quotation that is in no section as the model wrote it, so its check says not found", () => {
    const found = locateQuote("any person who asks for records under this Act", s3, [heading, s3]);
    assert.equal(found.located, false);
    assert.equal(found.section, s3);
    assert.equal(found.quote, "any person who asks for records under this Act");
  });

  it("checks the same words once, and at most two quotations", () => {
    const quote = "refers to any person who applies for information";
    const quotes = quotesToCheck({ quotes: [{ quote }, { quote }, { quote: "made up words one two three" }, { quote: "more made up words here" }] }, [s3, heading]);
    assert.equal(quotes.length, 2);
    assert.equal(quotes[0].quote, quote);
  });

  it("shows a quotation on one line", () => {
    const text = replyText({ answer: { covered: true, answer: "Any person may apply." }, checked: [{ section: s3, quote: '"applicant"\trefers to\nany person' }] });
    assert.match(text, /s\. 3: “"applicant" refers to any person”/);
  });

  it("treats an answer that says its section does not address the question as not covered (found live, 29 November)", () => {
    assert.equal(stretched({ covered: true, answer: "This section does not specifically address whether a landlord can lock someone out for late rent, but it implies that…" }), true);
    assert.equal(stretched({ covered: true, answer: "The sections don't deal with eviction." }), true);
    // Saying what the law does not require is an answer, not a stretch.
    assert.equal(stretched({ covered: true, answer: "Any person may apply. The law does not state that applicants must say why." }), false);
    assert.equal(stretched({ covered: false, answer: "The sections do not address this." }), false);
  });

  it("ignores the model's punctuation after a quotation's last word (found live, 29 November)", () => {
    const s21 = { anchor_id: "anc-s21", citation: "Child's Rights Act, 2003, s. 21", text: "21. No person under the age of 18 years is capable of contracting a valid marriage, and accordingly, a marriage so contracted is null and void." };
    const s277 = { anchor_id: "anc-s277", citation: "Child's Rights Act, 2003, s. 277", text: "277. In this Act, a child means a person under the age of 18 years." };
    const [only] = quotesToCheck({ quotes: [{ quote: "No person under the age of 18 years is capable of contracting a valid marriage;" }] }, [s277, s21]);
    assert.equal(only.section, s21);
    assert.equal(only.located, true);
    assert.equal(only.quote, "No person under the age of 18 years is capable of contracting a valid marriage");
  });

  it("folds a country the model put on a line by itself into the answer (found live, 29 November)", () => {
    assert.equal(
      tidyAnswer("The Child's Rights Act, 2003, s. 21 states that no person under 18 can marry.\n\nNigeria"),
      "The Child's Rights Act, 2003, s. 21 states that no person under 18 can marry. This is the law of Nigeria.",
    );
    // Dropped when the answer already names the country; other answers are left as they are.
    assert.equal(tidyAnswer("Under Nigeria's Act, any person may apply.\nNigeria."), "Under Nigeria's Act, any person may apply.");
    assert.equal(tidyAnswer("Every Rwandan has the right to education."), "Every Rwandan has the right to education.");
  });

  it("a cloud example's failure is worded for a reader who gave no key", async () => {
    const { cloudExampleError } = await import("../web/public/agents/runtime/device-model.js");
    assert.match(cloudExampleError("timeout").message, /could not be reached from this browser/);
    assert.match(cloudExampleError(new Error("AppCheck: 400 error")).message, /blocking Google's reCAPTCHA/);
    assert.match(cloudExampleError(new Error("[429] RESOURCE_EXHAUSTED quota")).message, /free cloud examples are used up/);
    assert.equal(cloudExampleError(new Error("boom")).code, "CLOUD_EXAMPLE_UNAVAILABLE");
    const notice = providerErrorNotice(cloudExampleError(new Error("AppCheck: 400 error")));
    assert.doesNotMatch(notice.text, /key and model/);
    assert.equal(notice.detail, "");
  });
});

describe("Ask AI searches only the countries a question names", () => {
  const SITE = ["ng", "rw"];
  // A stand-in for the site's search and the model, which keeps what each was asked.
  const turn = async (question) => {
    const scopes = [];
    let prompts = 0;
    const result = await runDeviceTurn({
      question,
      jurisdictions: SITE,
      mcp: {
        callTool: async (_name, args) => {
          scopes.push(args.jurisdictions);
          return JSON.stringify({ status: "ok", evidence: [] });
        },
      },
      model: { generateJson: async () => { prompts += 1; return { covered: false, quotes: [], answer: "" }; } },
    });
    return { ...result, scopes, prompts };
  };

  it("never answers about a country it does not search with another country's law", async () => {
    for (const [question, country] of [
      ["How long can police hold someone in Ghana?", "Ghana"],
      ["What notice must a Ugandan landlord give?", "Uganda"],
      ["Can I register a company in Nairobi?", "Kenya"],
      ["Quel est le droit applicable en Côte d’Ivoire ?", "Côte d'Ivoire"],
    ]) {
      const { text, scopes, prompts } = await turn(question);
      assert.deepEqual(scopes, [], question);
      assert.equal(prompts, 0, question);
      assert.ok(text.includes(`about ${country}`) && text.includes("Nigeria and Rwanda only"), text);
    }
  });

  it("searches all explicit countries or none", async () => {
    assert.deepEqual((await turn("Compare bail in Nigeria and Rwanda")).scopes.map(String).sort(), ["ng", "rw"]);
    assert.equal(scopeNote("Compare bail in Nigeria and Rwanda", SITE), "");
    const mixed = await turn("Can a Ghanaian open a company in Nigeria?");
    assert.deepEqual(mixed.scopes, []);
    assert.equal(mixed.prompts, 0);
    assert.match(mixed.text, /did not look for an answer about Ghana/);
  });

  it("requests scope without a default choice", async () => {
    for (const q of ["How long can the police hold someone?", "Rules in Lagos?", "Rules in Kigali?", "Rules in Nigera?"]) {
      const { text, scopes, prompts } = await turn(q);
      assert.deepEqual(scopes, []);
      assert.equal(prompts,0);
      assert.match(text, /Which jurisdiction/);
    }
  });

  it("tells apart countries whose names share words", () => {
    const named = (q) => countriesNamed(q).sort();
    assert.deepEqual(named("the Niger Delta and Benin City"), ["ng"]);
    assert.deepEqual(named("Niger"), ["ne"]);
    assert.deepEqual(named("South Sudan"), ["ss"]);
    assert.deepEqual(named("Guinea-Bissau and Equatorial Guinea"), ["gq", "gw"]);
    assert.deepEqual(named("Democratic Republic of the Congo"), ["cd"]);
    assert.deepEqual(named("Can my landlord evict me? Is bail a right?"), []);
    assert.deepEqual(named("anomaly, Malice, chador"), []);
  });

  it("knows the countries by their French names and by what their people and laws are called", () => {
    const named = (q) => countriesNamed(q).sort();
    assert.deepEqual(named("Quel droit en Ouganda ?"), ["ug"]);
    assert.deepEqual(named("Quelles lois ghanéennes ?"), ["gh"]);
    assert.deepEqual(named("la loi nigériane, le droit rwandais et une société kényane"), ["ke", "ng", "rw"]);
    assert.deepEqual(named("en Afrique du Sud, la loi sud-africaine"), ["za"]);
    assert.deepEqual(named("les lois tanzaniennes et ougandaises"), ["tz", "ug"]);
    assert.deepEqual(named("Nigerian, Kenyan, Ghanaian, Rwandan and Ugandan law"), ["gh", "ke", "ng", "rw", "ug"]);
    // Niger's people are not Nigeria's, nor South Sudan's Sudan's, in French as in English.
    assert.deepEqual(named("le droit nigérien"), ["ne"]);
    assert.deepEqual(named("Soudan du Sud, un Sud-Soudanais"), ["ss"]);
    assert.deepEqual(named("Guinée équatoriale et Guinée-Bissau"), ["gq", "gw"]);
    assert.deepEqual(named("République démocratique du Congo"), ["cd"]);
    // Words that only look like a country's: a benign case, a man called Maurice, and longer words.
    assert.deepEqual(named("un cas bénin, Maurice a signé le bail"), []);
    assert.deepEqual(named("ghanéennement, tchador, marocainerie, ougandaisement, genuine"), []);
    // A town this page does not list and a misspelling name no country: the answer's own line says
    // whose law was checked (checkedLawNote), so they are not guessed at here.
    assert.deepEqual(named("Bail in Tamale? Bail in Gahna?"), []);
  });

  // The sections of an own-key answer whose quotes were found, by record ID, as the page keeps them.
  const foundIn = (...ids) => ids.map((id) => ({ country: countryOfSource(id), regional: /^(aa|ecowas)-/.test(id), found: true }));
  const NG = "The quote found is from the law of Nigeria.";

  it("says whose law an own-key answer's quotes are from, and warns for a country asked about and not found", () => {
    const warns = (question, ids, text) => assert.deepEqual(checkedLawNote(question, foundIn(...ids)), { text, tone: "amber" });
    const says = (question, ids, text) => assert.deepEqual(checkedLawNote(question, foundIn(...ids)), { text, tone: "" });
    const noGhana = `${NG} No quote was found in the law of Ghana.`;
    warns("In Ghana, who can ask for information?", ["ng-foi-act-2011"], noGhana);
    warns("What does Ghanaian law say about bail?", ["ng-act"], noGhana);
    warns("Bail in Accra?", ["ng-act"], noGhana);
    warns("Quelle loi au Ghana ?", ["ng-act"], noGhana);
    warns("Quelles lois ghanéennes ?", ["ng-act"], noGhana);
    warns("Quel droit en Ouganda ?", ["ng-act"], `${NG} No quote was found in the law of Uganda.`);
    warns("Bail in Uganda and Ghana?", ["ng-act"], `${NG} No quote was found in the law of Uganda or Ghana.`);
    warns(
      "Bail in Uganda or Ghana",
      ["ng-acja-2015", "rw-law-1-2099", "ng-acja-2015"],
      "The quotes found are from the law of Nigeria and Rwanda. No quote was found in the law of Uganda or Ghana.",
    );
    // One country asked about and found does not answer for another asked about and not found.
    warns("Bail in Nigeria and Ghana?", ["ng-acja-2015"], noGhana);
    // A country the question did not name is shown, and is no fault while every country named has a quote.
    says("Bail in Ghana?", ["gh-law", "ng-act"], "The quotes found are from the law of Ghana and Nigeria.");
    says("Bail in Nigeria and Ghana?", ["ng-act", "gh-law"], "The quotes found are from the law of Nigeria and Ghana.");
    // A town this page does not know, a misspelling and no country at all: the country checked is still said.
    says("Bail in Tamale?", ["ng-act"], NG);
    says("Bail in Gahna?", ["ng-act"], NG);
    says("Can my landlord evict me?", ["ng-foi-act-2011"], NG);
    says("Bail in Nigeria?", ["ng-acja-2015"], NG);
  });

  it("names a regional or international text apart, and never as a country's law", () => {
    assert.deepEqual(checkedLawNote("Bail in Ghana?", foundIn("aa-unit", "ecowas-law")), {
      text: "The quotes found are from a regional or international text. No quote was found in the law of Ghana.",
      tone: "amber",
    });
    assert.deepEqual(checkedLawNote("Bail in Ghana?", foundIn("ng-act", "aa-ohada")), {
      text: "The quotes found are from the law of Nigeria, and from a regional or international text. No quote was found in the law of Ghana.",
      tone: "amber",
    });
    assert.deepEqual(checkedLawNote("Trade rules in Ghana", foundIn("gh-act-1", "ecowas-treaty-1993")), {
      text: "The quotes found are from the law of Ghana, and from a regional or international text.",
      tone: "",
    });
    assert.deepEqual(checkedLawNote("What does the treaty say?", foundIn("ecowas-treaty-1993")), {
      text: "The quote found is from a regional or international text.",
      tone: "",
    });
  });

  it("counts only a quote that was found as a country's law checked", () => {
    // Ghana's quote was not found and Nigeria's was: the failed one must not silence the warning.
    assert.deepEqual(
      checkedLawNote("Bail in Ghana?", [{ country: "gh", found: false }, { country: "ng", found: true }]),
      { text: `${NG} No quote was found in the law of Ghana.`, tone: "amber" },
    );
    // Nothing found: no claim about any country. The counts above it already say nothing was found.
    assert.deepEqual(checkedLawNote("Bail in Ghana?", [{ country: "ng", found: false }]), { text: "", tone: "" });
    assert.deepEqual(checkedLawNote("Bail in Ghana?", []), { text: "", tone: "" });
    assert.deepEqual(checkedLawNote("Bail in Ghana?", undefined), { text: "", tone: "" });
  });

  it("takes a section's country from Open Alvary's finding on the receipt before its ID", () => {
    const receipt = (sourceId, jurisdiction, relation) => ({
      claim: jurisdiction ? { jurisdiction } : {},
      findings: relation ? { applicability: { binds: "bound", relation } } : {},
      part: { source_id: sourceId },
    });
    // The check named Nigeria and Open Alvary found the section to be Nigeria's own law.
    assert.equal(countryOfReceipt(receipt("ng-foi-act-2011", "ng", "national")), "ng");
    assert.equal(countryOfReceipt(receipt("ng-foi-act-2011", "ng-la", "national")), "ng");
    // A regional text is no country's, whatever its ID begins with and whichever country was asked for.
    assert.equal(countryOfReceipt(receipt("za-regional", "gh", "regional_direct")), null);
    assert.equal(countryOfReceipt(receipt("za-regional", "gh", "treaty_in_force_for_state")), null);
    assert.equal(countryOfReceipt(receipt("ecowas-treaty-1993", "gh", "non_binding")), null);
    // A prefix is insufficient for older signed receipts without a national finding.
    assert.equal(countryOfReceipt(receipt("ng-foi-act-2011", "gh", "comparative")), null);
    assert.equal(countryOfReceipt(receipt("ng-foi-act-2011", "gh", null)), null);
    for (const status of ["does_not_bind", "not_in_force"]) {
      const signed = { status, part: { source_id: "za-regional" },
        findings: { quote: "exact", applicability: { relation: "comparative" } } };
      const context = { source_id: "za-regional", jurisdiction_id: "ng" };
      assert.equal(receiptOrigin(signed, { ...context, source_id: "wrong" }).country, null);
      assert.equal(receiptOrigin(signed, { ...context, treaty: true }).regional, true);
      const note = checkedLawNote("Ghana?", [{ ...receiptOrigin(signed, context), found: quoteFound(signed) }]);
      assert.match(note.text, /Nigeria.*Ghana/);
      assert.equal(note.tone, "amber");
      signed.findings.quote = "absent";
      assert.equal(quoteFound(signed), false);
    }
    for (const id of ["xx-local", "za-regional"]) {
      const origin = receiptOrigin({ part: { source_id: id } });
      const note = checkedLawNote("Ghana?", [{ ...origin, found: true }]);
      assert.match(note.text, /jurisdiction is unknown/);
      assert.doesNotMatch(note.text, /South Africa|regional or international/);
    }
    assert.equal(countryOfReceipt(receipt("gh-act-998-2019-7a02c57e", null, null)), null);
    assert.equal(countryOfReceipt(receipt("aa-ua-commercial", null, null)), null);
    assert.equal(countryOfReceipt(receipt("xx-id", null, null)), null);
    assert.equal(countryOfReceipt({}), null);
    assert.equal(countryOfSource("gh-act-998-2019-7a02c57e"), "gh");
    assert.equal(countryOfSource("ecowas-treaty-1993"), null);
    assert.equal(countryOfSource("xx-id"), null);
  });

  it("a site that lists another country searches it", () => {
    assert.deepEqual(countriesForQuestion("bail in Ghana", ["ng", "gh"]), ["gh"]);
    assert.equal(scopeNote("bail in Ghana", ["ng", "gh"]), "");
    assert.equal(scopeNote("bail in Ghana", []), "");
  });
});


describe("conclusions depend on complete checks", () => {
  const quote="An application for inspection must be made in writing";
  const answer="An inspection is allowed. “"+quote+"”";
  const match={quote,found:true};
  it("withholds on a failed, limited, truncated or absent check",()=>{
    assert.doesNotMatch(supportedAnswer(answer,[match]), /An inspection is allowed/);
    assert.match(supportedAnswer(answer,[match]), /application for inspection/);
    const mixed = supportedAnswer(answer + " You are also exempt from tax.", [match]);
    assert.doesNotMatch(mixed, /exempt from tax/);
    assert.match(mixed, /withheld/);
    for (const checks of [[],[match,{quote:"Another",found:false}],
        [{...match,limitation:"not_in_force"}],[{...match,limitation:"does_not_bind"}],
        [{quote:quote.slice(0,25),found:true}]]){
      assert.doesNotMatch(supportedAnswer(answer,checks),/inspection/);
    }
    assert.doesNotMatch(supportedAnswer(answer,[match],1),/inspection/);
    assert.doesNotMatch(supportedAnswer(answer+" “A second unsupported assertion is also inserted here.”",[match]),/inspection/);
  });
});

describe("Ask AI fit, evidence and release checks", () => {
  const quote = "An application for inspection must be made in writing";
  const draft = "The section calls for a written application.";
  const source = {
    anchor_id:"a1", source_id:"s1", version_id:"v1", jurisdiction_id:"ng", language:"en",
    unit:"provision", citation:"Example Act, s.1", text:quote + ".", complete:true,
  };
  const pack = (units) => ({
    schema_version:"oa-evidence-1", status:"results", evidence:units,
    coverage:{ incomplete_evidence:false, omitted_units:0, degraded:[], unsupported:[] },
  });
  const ask = async ({ units=[source], change, fit=() => ({ answers:true }), receipt, answer } = {}) => {
    const {createHash} = await import("node:crypto");
    const evidence = pack(units.map(u => ({ ...u, span_hash:createHash("sha256").update(u.text).digest("hex") })));
    change?.(evidence);
    const calls = [];
    const prompts = [];
    const result = await runDeviceTurn({
      question:"How do I apply in Nigeria?", jurisdictions:["ng","rw"],
      mcp:{callTool:async (name, args) => {
        calls.push([name,args]);
        if (name === "retrieve_evidence") return JSON.stringify(evidence);
        const check = {status:"words_found",part:{...evidence.evidence[0]},findings:{quote:"exact"}};
        receipt?.(check);
        return JSON.stringify({receipt:check});
      }},
      model:{generateJson:async prompt => {
        prompts.push(prompt);
        if (prompt.startsWith("Decide whether")) return fit(prompt);
        return answer || { covered:true,answer:draft,quotes:[{quote}] };
      }},
    });
    return {...result, calls, prompts};
  };

  it("binds the actual draft, question and fifth unit to fit, and the quote to the exact anchor", async () => {
    const units = [source,...Array.from({length:4},(_,i)=>({
      ...source, anchor_id:"other"+i, text:"Distinct exception number " + i,
    }))];
    const ok = await ask({units});
    assert.match(ok.text,/written application/);
    assert.ok(ok.prompts[1].includes(draft));
    assert.ok(ok.prompts[1].includes("Distinct exception number 3"));
    assert.deepEqual(ok.calls[0][1].jurisdictions,["ng"]);
    assert.deepEqual(ok.calls[1],["check_claim",{anchor_id:"a1",quote,jurisdiction:"ng",language:"en"}]);
    const negative = await ask({units,fit:p=>({answers:!p.includes("Distinct exception number 3")})});
    assert.doesNotMatch(negative.text,/written application/);
    assert.equal(negative.calls.length,1);
  });

  it("withholds on a negative, incomplete, malformed, failed or timed out fit without retrying", async () => {
    for (const fit of [()=>undefined,()=>null,()=>({answers:1}),()=>({}),()=>({answers:false}),
      ()=>({answers:true,contrary:true}),()=>{throw Error("timeout")},()=>Promise.reject(Error("offline"))]) {
      const output = await ask({fit});
      assert.doesNotMatch(output.text,/written application/);
      assert.equal(output.prompts.length,2);
      assert.equal(output.calls.length,1);
    }
  });

  it("keeps citation years and quoted dates distinct from historical requests", () => {
    for (const title of ["Copyright Act 2022", "Act of 2022", "May I inspect the register?",
        "Act 12/2026", "Interpret section 3.2.1", "Interpret section 3.2.10",
        "s.3.2.10", "reg.19.6.10", "règlement 19.6.10", "subsection 3.2.10",
        "Chapter 1.2.15", "Part 1.2.15", "item 1.2.15", "Rule 12.1.15 — 12.1.20",
        "reg. 19.6.10", "Rule 12.1.15", "Order 10.2.12", "Schedule 1.2.15",
        "sections 3.2.10 and 3.2.11", "paragraph 4.2.12 and 4.2.13",
        "art. 3.2.10 and 3.2.11", "articles 3.2.10, 3.2.11 et 3.2.12", "Article 12.10.24", 'Quote "12/19/2026" in the notice',
        'What does “before March 2024” mean?' ]) assert.equal(datedRequestNotice(title), "", title);
  });

  for (const count of [3, 4, 5]) it("checks both countries with " + count + " available hits each", async () => {
    const {createHash} = await import("node:crypto");
    const unit = (country, n) => {
      const text = country + " rule " + n + " requires a written application for inspection.";
      return {...source, jurisdiction_id:country, anchor_id:country+n, text,
        source_id:country, version_id:country+"-v", span_hash:createHash("sha256").update(text).digest("hex")};
    };
    const result = await runDeviceTurn({
      question:"Compare inspection in Nigeria and Rwanda.", jurisdictions:["ng","rw"],
      mcp:{callTool:async (name,args) => {
        if (name === "retrieve_evidence") {
          const units = Array.from({length:count},(_,i)=>unit(args.jurisdictions[0],i));
          return JSON.stringify(pack(units.slice(0,args.max_units)));
        }
        return JSON.stringify({receipt:{status:"words_found",part:unit(args.jurisdiction,0),findings:{quote:"exact"}}});
      }},
      model:{generateJson:async prompt => prompt.startsWith("Decide whether") ? {answers:true} : {
        covered:true, answer:"Both countries require a written application.",
        quotes:["ng","rw"].map(country=>({quote:unit(country,0).text})),
      }},
    });
    assert.equal(result.answer?.covered,true,result.text);
    assert.equal(result.sections.length,6);
    assert.deepEqual(result.checked.map(c=>[c.section.jurisdiction_id,c.found]),[["ng",true],["rw",true]]);
  });

  it("refuses a server that exceeds one country's budget even if the combined pack fits",async()=>{
    const {createHash} = await import("node:crypto");
    const result = await runDeviceTurn({
      question:"Compare inspection in Nigeria and Rwanda.", jurisdictions:["ng","rw"],
      mcp:{callTool:async (_,args) => {
        const [country] = args.jurisdictions;
        assert.equal(args.max_units,3);
        return JSON.stringify(pack(Array.from({length:country==="rw"?4:2},(_,i)=>({
          ...source, jurisdiction_id:country, anchor_id:country+i,
          span_hash:createHash("sha256").update(source.text).digest("hex"),
        }))));
      }},
    });
    assert.equal(result.answer,null);
    assert.deepEqual(result.sections,[]);
  });

  it("declines historical requests before calling a provider or searching a modern edition",async()=>{
    for (const question of ["In Nigeria as of 1 August 2025?", "Au Rwanda en vigueur le 1 novembre 2025 ?",
      "Ghana in 2025", "Nigeria on 2025-06-30", "Nigeria on 12/19/2026?", "Rule 12.1.15 on 12.1.25",
      "articles 3.2.10 et 3.2.11 le 19.12.2026", "Order 10.2.12 on 12/19/2026", "Interpret section 3.2.10 on 12/19/2026",
      "Interpret section 3.2.10, 03.04.26", "Interpret section 3.2.10 and 03.04.26",
      "Interpret section 3.2.10, 19.12.26", "Explain section 3.2.10 to 03.04.26",
      "see 3.2.10", "sections 3.2.10, 3.2.11 and 19.12.26",
      // A labelled first reference that is date-shaped is not a provision address.
      "section 03.04.26", "s.03.04.26", "What does section 03.04.26 say?", "art. 03.04.26 et 3.2.11",
      "section 3.2.10, section 03.04.26", "sections 3.2.10 to 03.04.26 in Ghana", "section 2025.08.01",
      "article 01.08.2025", "règlement 03.04.26",
      "Nigeria on 19/12/2026?", "What applied in Ghana on 03/04/26?",
      "Au Rwanda le 19/12/2026 ?", "Nigeria on 2025/8/1?", "Ghana on 1.8.2025?",
      "Nigeria on 19 - 12 - 2026?",
      "What was Nigeria's law on August 1, 2025?", "What was Nigeria's law in August 2025?",
      "What was Nigeria's law before March 2024?", "Quelle était la loi au Rwanda en août 2025 ?",
      "What did Nigeria's law say last year?", "Au Rwanda le 1er février 2024 ?",
      "Quelle était la loi l’an dernier ?", "What applied on Aug. 1st, 2025?"]) {
      assert.ok(datedRequestNotice(question), question);
      let mcpCalls = 0, modelCalls = 0;
      const result=await runDeviceTurn({
        question,
        jurisdictions:["ng","rw","gh"],
        mcp:{callTool:async()=>{ mcpCalls += 1; throw Error("must not call mcp"); }},
        model:{generateJson:async()=>{ modelCalls += 1; throw Error("must not call model"); }},
      });
      assert.match(result.text,/cannot verify the law on a requested date/);
      assert.equal(mcpCalls, 0, question);
      assert.equal(modelCalls, 0, question);
    }
  });

  it("does not let one favourable verdict approve additional unmarked claims", async () => {
    for (const extra of [" The fee is waived.", " No fee applies!", "\nFree for everyone.", "; no fee applies", "免费。全部免费"]) {
      const output = await ask({answer:{covered:true,answer:draft+extra,quotes:[{quote}]}});
      assert.equal(output.answer.covered,false);
      assert.equal(output.calls.length,1);
      assert.doesNotMatch(output.text,/written application/);
    }
  });

  it("does not submit out-of-scope, abbreviated or incomplete evidence to a model", async () => {
    for (const change of [
      e=>e.evidence[0].language="fr", e=>e.evidence[0].jurisdiction_id="rw",
      e=>e.evidence[0].text="x".repeat(1200)+"except on Sunday",
      e=>e.evidence[0].text+="Changed.", e=>e.evidence[0].complete=false,
      e=>e.coverage.omitted_units=1, e=>e.coverage.degraded=["timeout"], e=>e.status="degraded",
      e=>e.evidence[0].warnings=["stale"], e=>e.evidence[0].unapplied_changes_total=1,
      e=>e.evidence[0].regional={},e=>delete e.evidence[0].version_id,
      e=>e.evidence.push(e.evidence[0]), e=>e.evidence[0].unit="document",
    ]) {
      const output = await ask({change});
      assert.equal(output.prompts.length,0);
      assert.equal(output.calls.length,1);
      assert.doesNotMatch(output.text,/written application/);
    }
  });

  it("rejects an edition swap, ambiguity, failed check, omission or qualified receipt", async () => {
    for (const receipt of [r=>r.part.anchor_id="a2",r=>r.part.version_id="v2",r=>r.part.language="fr",
      r=>r.status="ambiguous",r=>r.status="not_in_force",r=>r.status="does_not_bind",
      r=>r.findings.quote="with_omissions",r=>r.findings.qualifications_total=1,
      r=>r.findings.newer_text={},r=>{throw Error("unavailable")}]) {
      const output = await ask({receipt});
      assert.doesNotMatch(output.text,/written application/);
      assert.equal(output.answer.covered,false);
    }
  });

  it("retains no questions, answer previews or payloads in Law check trace events or spans", async () => {
    const { TraceBus } = await import("../web/public/agents/runtime/trace.js");
    const bus = new TraceBus();
    bus.metadataOnly = true;
    const run = bus.start("run",{input:"secret-question",streamToken:"turn-stream-1"});
    const tool = bus.start("tool",{parent:run, tool:"check_claim",args:{quote:"secret-quote"}});
    bus.update(tool,{resultPreview:"secret-evidence"});
    bus.note("agent_result",{parent:run,text:"secret-response"});
    bus.fail(tool,new Error("secret-error"));
    bus.end(run,{answerPreview:"secret-conclusion"});
    const encoded = JSON.stringify([bus.export(), [...bus.spans.values()]]);
    assert.doesNotMatch(encoded,/secret-/);
    assert.match(encoded,/check_claim/);
  });
});
