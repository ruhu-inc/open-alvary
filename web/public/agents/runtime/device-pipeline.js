// device-pipeline.js — one chat turn answered by Gemini Nano on the visitor's computer.
// Added by agentic-web. See README.md in this folder.
//
// A small model invents laws when it answers from memory. So here it never does: the site
// finds the sections first, the model explains only those, and every quotation it gives is
// checked against the published text.
//
//   1. Find: the site's MCP search tool, with no model, returns candidate sections and their words
//      for each country. If they do not answer the question, the model turns it into the words a
//      law would use and the search runs once more.
//   2. Explain: the on-device model writes a short plain answer from those sections only,
//      with the section number and exact words of each quotation, as JSON.
//   3. Check: every quotation goes to check_claim. The page shows each receipt.
//   4. Show: the answer, each quotation with its law, and what was checked.

const MAX_SECTIONS = 4;
// Up to this many sections in all go to the model, from every country searched.
const MAX_TOTAL_SECTIONS = 6;
const MAX_SECTION_CHARS = 1200;
const MAX_QUOTES = 2;

export const ANSWER_SCHEMA = {
  type: "object",
  required: ["covered", "answer", "quotes"],
  additionalProperties: false,
  properties: {
    covered: { type: "boolean" },
    answer: { type: "string" },
    quotes: {
      type: "array",
      items: {
        type: "object",
        required: ["section", "quote"],
        additionalProperties: false,
        properties: { section: { type: "integer" }, quote: { type: "string" } },
      },
    },
  },
};

// Country names for the jurisdictions Open Alvary publishes, so the model can say whose law it is.
const COUNTRIES = { ng: "Nigeria", rw: "Rwanda", gh: "Ghana", ke: "Kenya", za: "South Africa" };

export function answerPrompt(question, sections) {
  const listed = sections
    .map((s, i) => `[${i + 1}] ${s.country ? `(${s.country}) ` : ""}${s.citation}\n${s.text}`)
    .join("\n\n");
  return `You help people understand the law. You are not a lawyer and do not give legal advice.

Use ONLY the numbered sections below, copied from laws published by Open Alvary. Do not use anything you remember about other laws.

A section answers the question only if it is about the same subject and situation. A section about a different subject (for example customs officers, the armed forces or tax, when the question is about the police, a landlord or a shop) does not answer it, even if it shares some words.
If none of the sections answers the question, set "covered" to false, give no quotes, and say in one sentence that the sections found do not answer it.
Each section says which country's law it is. Use a section only if it is from the country the question is about; if the question names no country, say which country's law you are using.
Otherwise set "covered" to true, answer in two to four short plain-English sentences, and in "quotes" give the section number and the exact words you rely on, copied character for character from that section, without adding quotation marks around them (one or two quotes, each at least eight words).

Sections:
${listed || "(none found)"}

Question: ${question}`;
}

// A second try: the visitor's everyday words, turned into the words a law would use, on the computer.
// The search matches words, so "not tell me why" alone does not find "informed of the grounds".
export const SEARCH_WORDS_SCHEMA = {
  type: "object",
  required: ["words"],
  additionalProperties: false,
  properties: { words: { type: "string" } },
};

export function searchWordsPrompt(question) {
  return `Rewrite this question as 8 to 20 search words that a law about it would use, such as the legal terms for the people, acts and rights involved. Do not answer the question. Do not name a law unless the question names it.

Question: ${question}`;
}

// The search query: the question as asked, followed by the legal words (if any).
export function searchQuery(question, words) {
  const extra = String(words || "").replace(/\s+/g, " ").trim().slice(0, 300);
  return extra ? `${question} ${extra}` : question;
}

// The sections retrieve_evidence returned, in the form the prompt and the checks use.
export function sectionsFromEvidence(evidence) {
  return (evidence?.evidence || [])
    .filter((unit) => unit && unit.anchor_id && typeof unit.text === "string" && unit.text.trim())
    .slice(0, MAX_SECTIONS)
    .map((unit) => ({
      anchor_id: unit.anchor_id,
      citation: unit.citation || unit.title || "",
      country: COUNTRIES[unit.jurisdiction_id] || "",
      text: unit.text.slice(0, MAX_SECTION_CHARS),
    }));
}

// Small models often wrap a quotation in its own quote marks, which are not the law's words.
// Marks inside the quotation, such as a defined term in "applicant", are kept.
const MARK_PAIRS = [['"', '"'], ["'", "'"], ["\u201c", "\u201d"], ["\u2018", "\u2019"]];
function balancedInside(inner, open, close) {
  if (open !== close) {
    let depth = 0;
    for (const ch of inner) {
      if (ch === open) depth += 1;
      else if (ch === close && --depth < 0) return false;
    }
    return depth === 0;
  }
  const at = [...inner].flatMap((ch, i) => (ch === open ? [i] : []));
  if (at.length % 2) return false;
  // The first mark inside must open a quoted term: at the start or after a space or bracket.
  return !at.length || at[0] === 0 || /[\s(\[]/.test(inner[at[0] - 1]);
}

export function stripOuterQuoteMarks(text) {
  let value = String(text || "").trim();
  for (let changed = true; changed;) {
    changed = false;
    for (const [open, close] of MARK_PAIRS) {
      if (value.length > 2 && value.startsWith(open) && value.endsWith(close)) {
        const inner = value.slice(open.length, value.length - close.length);
        // Not when the outer marks belong to quoted terms at the two ends, as in
        // "applicant" means a "person": inside, every mark must pair up, opening first.
        if (balancedInside(inner, open, close)) {
          value = inner.trim();
          changed = true;
        }
      }
    }
  }
  return value;
}

// Keep only quotations that name a section we gave the model, at most three.
export function quotesToCheck(answer, sections) {
  const out = [];
  for (const q of answer?.quotes || []) {
    const section = sections[Number(q?.section) - 1];
    const quote = stripOuterQuoteMarks(q?.quote);
    if (section && quote) out.push({ section, quote });
    if (out.length >= MAX_QUOTES) break;
  }
  return out;
}

// Open Alvary limits how many calls one connection makes; say so plainly, with the wait it gives.
function parseToolText(text) {
  if (typeof text !== "string") throw new Error("Open Alvary did not answer. Try again shortly.");
  const body = text.replace(/^MCP tool error:\s*/, "");
  const limited = body.match(/^rate_limited\b.*?(\d+)\s*seconds?/);
  if (limited || body.startsWith("rate_limited")) {
    const seconds = limited ? Number(limited[1]) : 60;
    const error = new Error(`Too many questions from your connection just now. Try again in ${seconds} ${seconds === 1 ? "second" : "seconds"}.`);
    error.retryAfterSeconds = seconds;
    throw error;
  }
  if (text.startsWith("MCP tool error:") || /^[a-z_]+: /.test(body) && !body.startsWith("{")) {
    throw new Error(`Open Alvary could not answer: ${body}`);
  }
  return JSON.parse(text);
}

// Open Alvary's limit for one connection: a short wait is waited out and the call made again, at
// most twice, with up to a second of random extra so many visitors do not all retry at once. A longer
// wait is reported to the visitor instead.
export const RETRY_MAX_WAIT_SECONDS = 15;
export const RETRY_ATTEMPTS = 2;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export async function callWithRetry(call, { onWait, wait = sleep, random = Math.random } = {}) {
  for (let attempt = 0; ; attempt += 1) {
    try {
      return parseToolText(await call());
    } catch (error) {
      const seconds = error.retryAfterSeconds;
      if (seconds == null || seconds > RETRY_MAX_WAIT_SECONDS || attempt >= RETRY_ATTEMPTS) throw error;
      onWait?.(seconds);
      await wait(seconds * 1000 + Math.round(random() * 1000));
    }
  }
}

// Which countries to search: those the question names, or else the first the site lists. One search
// per country keeps each question within Open Alvary's limits for one connection.
const COUNTRY_WORDS = {
  ng: /\b(nigeria|nigerian|lagos|abuja|kano|ibadan|port harcourt)\b/i,
  rw: /\b(rwanda|rwandan|kigali)\b/i,
};
export function countriesForQuestion(question, jurisdictions) {
  const named = jurisdictions.filter((j) => COUNTRY_WORDS[j]?.test(question));
  return named.length ? named : jurisdictions.slice(0, 1);
}

const FOUND = new Set(["exact", "normalised", "with_omissions"]);

// The chat's text: the answer and the words it relies on. The page draws a receipt for each
// check itself, so found or not found is not repeated here.
export function replyText({ answer, checked }) {
  const lines = [String(answer?.answer || "").trim()];
  for (const c of checked) lines.push("", `${c.section.citation}: “${c.quote}”`);
  if (answer && !answer.covered) {
    lines.push("", "Try naming the law or the country, or use Check a quote with a section you know.");
  }
  lines.push("", checked.length
    ? "Answered on this computer by Gemini Nano, a small model. Each quotation above was checked against the published law."
    : "Answered on this computer by Gemini Nano, a small model.");
  return lines.join("\n");
}

// Each country is searched on its own, so one country's laws cannot crowd out another's, and the
// model gets the best few from each, alternating, labelled with the country.
export function mergeByCountry(lists, limit = MAX_TOTAL_SECTIONS) {
  const out = [];
  const seen = new Set();
  for (let i = 0; out.length < limit && lists.some((list) => i < list.length); i += 1) {
    for (const list of lists) {
      const section = list[i];
      if (section && !seen.has(section.anchor_id) && out.length < limit) {
        seen.add(section.anchor_id);
        out.push(section);
      }
    }
  }
  return out;
}

/**
 * Run one turn.
 * :param mcp: An McpClient for the site's MCP server (callTool(name, args, span) → text).
 * :param model: A DeviceModel.
 * :param question: The visitor's message.
 * :param jurisdictions: The countries to search, each on its own (default: all, in one search).
 * :param step: Runs one step, (name, fn) → fn(); the engine records it in its trace.
 * :return: { text, sections, answer, checked }.
 */
export async function runDeviceTurn({ mcp, model, question, parentSpan, onStatus, step, notify, wait, jurisdictions = [], language = "en" }) {
  const run = step || ((_name, fn) => fn());
  // One call to Open Alvary, as a step, waiting out a short limit.
  const tool = (name, args) => run(name, () => callWithRetry(() => mcp.callTool(name, args, parentSpan), {
    wait,
    onWait: (seconds) => {
      const line = `Waiting ${seconds} ${seconds === 1 ? "second" : "seconds"} for Open Alvary's limit, then continuing…`;
      onStatus?.(line);
      notify?.(name, line);
    },
  }));
  const scopes = jurisdictions.length ? countriesForQuestion(question, jurisdictions).map((j) => [j]) : [null];
  const search = async (query) => {
    const lists = [];
    for (const scope of scopes) {
      const args = { query, language, max_units: MAX_SECTIONS };
      if (scope) args.jurisdictions = scope;
      const evidence = await tool("retrieve_evidence", args);
      lists.push(sectionsFromEvidence(evidence));
    }
    return mergeByCountry(lists);
  };
  const explain = (sections) => run("gemini_nano_on_this_computer", () => model.generateJson(answerPrompt(question, sections), ANSWER_SCHEMA));

  // First the question as asked: the search matches its words.
  onStatus?.("Searching the published laws…");
  let sections = await search(question);
  onStatus?.("Writing a plain answer on this computer…");
  let answer = await explain(sections);
  if (answer && answer.covered && !quotesToCheck(answer, sections).length) answer = { ...answer, covered: false };

  // If those sections do not answer it, once more with the words a law would use.
  if (!answer?.covered) {
    let words = "";
    try {
      words = (await run("gemini_nano_search_words", () => model.generateJson(searchWordsPrompt(question), SEARCH_WORDS_SCHEMA)))?.words || "";
    } catch {
      // Keep the first answer.
    }
    if (words.trim()) {
      const more = await search(searchQuery(question, words));
      const fresh = more.filter((m) => !sections.some((s) => s.anchor_id === m.anchor_id));
      if (fresh.length) {
        const second = await explain(more);
        if (second?.covered) {
          sections = more;
          answer = second;
        }
      }
    }
  }

  // An answer with no quotation from the sections is treated as not covered.
  if (answer && answer.covered && !quotesToCheck(answer, sections).length) answer = { ...answer, covered: false };

  const checked = [];
  if (answer?.covered) {
    const quotes = quotesToCheck(answer, sections);
    if (quotes.length) onStatus?.("Checking each quotation against the published text…");
    for (const { section, quote } of quotes) {
      let found = false;
      let status = "";
      try {
        const result = await tool("check_claim", { anchor_id: section.anchor_id, quote });
        const receipt = result.receipt || result;
        status = receipt.status || "";
        found = FOUND.has(receipt.findings?.quote);
      } catch (error) {
        status = `not checked: ${error.message}`;
      }
      checked.push({ section, quote, found, status });
    }
  }
  return { text: replyText({ answer, checked }), sections, answer, checked };
}
