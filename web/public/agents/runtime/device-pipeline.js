// device-pipeline.js — one chat turn answered by Gemini Nano on the visitor's computer.
// Added by agentic-web. See README.md in this folder.
//
// A small model invents laws when it answers from memory. So here it never does: the site
// finds the sections first, the model explains only those, and every quotation it gives is
// checked against the published text.
//
//   1. Find: the site's MCP search tool (no model) returns candidate sections and their words.
//   2. Explain: the on-device model writes a short plain answer from those sections only,
//      with the section number and exact words of each quotation, as JSON.
//   3. Check: every quotation goes to check_claim. The page shows each receipt.
//   4. Show: the answer, each quotation with its law, and what was checked.

const MAX_SECTIONS = 4;
const MAX_SECTION_CHARS = 1500;
const MAX_QUOTES = 3;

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

If none of the sections answers the question, set "covered" to false and say in one sentence that Open Alvary has no published section on it.
Each section says which country's law it is. Use a section only if it is from the country the question is about; if the question names no country, say which country's law you are using.
Otherwise set "covered" to true, answer in two to four short plain-English sentences, and in "quotes" give the section number and the exact words you rely on, copied character for character from that section, without adding quotation marks around them (one to three quotes, each at least eight words).

Sections:
${listed || "(none found)"}

Question: ${question}`;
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

function parseToolText(text) {
  if (typeof text !== "string" || text.startsWith("MCP tool error:")) {
    throw new Error(typeof text === "string" ? text : "The search tool did not answer.");
  }
  return JSON.parse(text);
}

const FOUND = new Set(["exact", "normalised", "with_omissions"]);

// The chat's text: the answer and the words it relies on. The page draws a receipt for each
// check itself, so found or not found is not repeated here.
export function replyText({ answer, checked }) {
  const lines = [String(answer?.answer || "").trim()];
  for (const c of checked) lines.push("", `${c.section.citation}: “${c.quote}”`);
  lines.push("", checked.length
    ? "Answered on this computer by Gemini Nano, a small model. Each quotation above was checked against the published law."
    : "Answered on this computer by Gemini Nano, a small model.");
  return lines.join("\n");
}

/**
 * Run one turn.
 * :param mcp: An McpClient for the site's MCP server (callTool(name, args, span) → text).
 * :param model: A DeviceModel.
 * :param question: The visitor's message.
 * :param onStatus: Called with a short line for each step.
 * :return: { text } for the chat.
 */
export async function runDeviceTurn({ mcp, model, question, parentSpan, onStatus, language = "en" }) {
  onStatus?.("Finding the sections…");
  const evidence = parseToolText(await mcp.callTool("retrieve_evidence", { query: question, language, max_units: MAX_SECTIONS }, parentSpan));
  const sections = sectionsFromEvidence(evidence);

  onStatus?.("Writing a plain answer on this computer…");
  const answer = await model.generateJson(answerPrompt(question, sections), ANSWER_SCHEMA);

  const checked = [];
  if (answer?.covered) {
    const quotes = quotesToCheck(answer, sections);
    if (quotes.length) onStatus?.("Checking each quotation against the published text…");
    for (const { section, quote } of quotes) {
      let found = false;
      let status = "";
      try {
        const result = parseToolText(await mcp.callTool("check_claim", { anchor_id: section.anchor_id, quote }, parentSpan));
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
