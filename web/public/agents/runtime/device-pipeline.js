// device-pipeline.js — one chat turn answered by Gemini Nano on the visitor's computer.
// Added by agentic-web. See README.md in this folder.
//
// A small model invents laws when it answers from memory. So here it never does: the site
// finds the sections first, the model explains only those, and every quotation it gives is
// checked against the published text.
//
//   1. Find: the site's MCP search tool, with no model, returns candidate sections and their words
//      for each country the question names. One that names only countries the site does not search
//      stops here and says so. If they do not answer the question, the model turns it into the words a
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
  required: ["covered", "quotes", "answer"],
  additionalProperties: false,
  // In this order: the model copies the words it relies on before it writes the answer from them.
  properties: {
    covered: { type: "boolean" },
    quotes: {
      type: "array",
      items: {
        type: "object",
        required: ["quote"],
        additionalProperties: false,
        properties: { quote: { type: "string" } },
      },
    },
    answer: { type: "string" },
  },
};

// Each section is headed by its citation only, with no list number: a small model wrote "section 2"
// for the second section listed, which is not the law's numbering. Which section a quotation comes
// from is found from its words (quotesToCheck).
// Country names for the jurisdictions Open Alvary publishes, so the model can say whose law it is.
const COUNTRIES = { ng: "Nigeria", rw: "Rwanda", gh: "Ghana", ke: "Kenya", za: "South Africa" };

export function answerPrompt(question, sections) {
  const listed = sections
    .map((s) => `=== ${s.country ? `(${s.country}) ` : ""}${s.citation} ===\n${s.text}`)
    .join("\n\n");
  return `You help people understand the law. You are not a lawyer and do not give legal advice.

Use ONLY the sections below, each headed by its law and section, copied from laws published by Open Alvary. Do not use anything you remember about other laws.

A section answers the question only if it is about the same subject and situation. A section about a different subject (for example customs officers, the armed forces or tax, when the question is about the police, a landlord or a shop) does not answer it, even if it shares some words.
If none of the sections answers the question, set "covered" to false, give no quotes, and say in one sentence that the sections found do not answer it. If you would have to say that a section does not directly address the question, or that it only implies an answer, it does not answer it.
Each section says which country's law it is. Use a section only if it is from the country the question is about; if the question names no country, say which country's law you are using.
Otherwise set "covered" to true. First, in "quotes", give the exact words you rely on, copied character for character from one section, without adding quotation marks around them (one or two quotes, each at least eight words). Then, in "answer", answer in two to four short plain-English sentences that say only what those quoted words say. Keep each number, time limit and condition with the words it belongs to.
In "answer", name a law and its section only as its heading gives them, such as "s. 21" or "art. 29", or do not name the section at all.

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

// The search is asked for as many units as it gives (five), as some are not provisions.
const SEARCH_UNITS = 5;

// The sections retrieve_evidence returned, in the form the prompt and the checks use. Only provisions:
// a "document" unit is a law's title and preamble and a "container_run" the words between provisions
// (such as a heading or the list of sections), so neither is a section a quotation can rest on.
export function sectionsFromEvidence(evidence) {
  return (evidence?.evidence || [])
    .filter((unit) => unit && unit.anchor_id && typeof unit.text === "string" && unit.text.trim())
    .filter((unit) => !unit.unit || unit.unit === "provision")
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

// Text folded for finding a quotation: quote marks dropped, every run of spaces, tabs and line breaks
// made one space, and lower case. `map` gives, for each folded character, where it came from.
const QUOTE_MARK = /["'“”‘’]/;
function fold(text) {
  let out = "";
  const map = [];
  let space = false;
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    if (QUOTE_MARK.test(ch)) continue;
    if (/\s/.test(ch)) {
      space = out.length > 0;
      continue;
    }
    if (space) {
      out += " ";
      map.push(i);
      space = false;
    }
    for (const lower of ch.toLowerCase()) {
      out += lower;
      map.push(i);
    }
  }
  return { out, map };
}

const unbalanced = (s) => (s.match(/"/g) || []).length % 2 === 1
  || (s.match(/“/g) || []).length !== (s.match(/”/g) || []).length;

// Where a quotation is in the sections: a small model copies the law's words but may space them
// differently, move a quote mark or name the wrong section. The section that holds the words is
// searched first in the one named, then the others, and the law's own characters are returned.
// A quotation in no section is returned as written, so its check says the words were not found.
export function locateQuote(quote, named, sections) {
  const wanted = fold(quote).out;
  if (wanted.split(" ").length < 3) return { section: named, quote, located: false };
  for (const section of [named, ...sections.filter((s) => s !== named)]) {
    if (!section) continue;
    const { text } = section;
    const folded = fold(text);
    const at = folded.out.indexOf(wanted);
    if (at < 0) continue;
    let start = folded.map[at];
    let end = folded.map[at + wanted.length - 1] + 1;
    if (start > 0 && QUOTE_MARK.test(text[start - 1])) start -= 1;
    if (end < text.length && QUOTE_MARK.test(text[end]) && unbalanced(text.slice(start, end))) end += 1;
    return { section, quote: text.slice(start, end).trim(), located: true };
  }
  return { section: named, quote, located: false };
}

// The section a quotation shares the most words with: where it is checked when it is in no section,
// so the check says the words were not found there.
function closestSection(quote, sections) {
  const words = new Set(fold(quote).out.split(" "));
  let best = sections[0];
  let bestScore = -1;
  for (const section of sections) {
    const score = fold(section.text).out.split(" ").filter((w) => words.has(w)).length;
    if (score > bestScore) [best, bestScore] = [section, score];
  }
  return best;
}

// The quotations to check, at most two, each in the section that holds its words.
export function quotesToCheck(answer, sections) {
  const out = [];
  if (!sections.length) return out;
  for (const q of answer?.quotes || []) {
    // The punctuation after the last word is the model's, not part of what it quotes: it ended
    // s. 21's words with ";" where the law goes on after a comma.
    const written = stripOuterQuoteMarks(q?.quote).replace(/[\s;:,.]+$/, "");
    if (!written) continue;
    const found = locateQuote(written, closestSection(written, sections), sections);
    if (out.some((o) => o.section === found.section && o.quote === found.quote)) continue;
    out.push(found);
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

// The countries a question can name: each one's words, by jurisdiction, in English and French. The site
// searches only those it lists; the rest are known so that a question about Ghana is never answered with
// Nigeria's law. Towns beyond the few here and misspellings are not listed: no list of them would end.
// An own-key answer says whose law its quotes are from in every case (checkedLawNote), which covers them.
const AFRICA = {
  ng: ["Nigeria", "nig[eé]ria|nig[eé]rian(?:e)?s?|lagos|abuja|kano|ibadan|port harcourt|benin city|niger (?:delta|state)"],
  rw: ["Rwanda", "rwandans?|rwandese|rwandais(?:e)?s?|kigali"],
  gh: ["Ghana", "ghanaians?|ghan[eé]en(?:ne)?s?|accra|kumasi"],
  ke: ["Kenya", "k[eé]nya|k[eé]nyan(?:e)?s?|nairobi|mombasa"],
  za: ["South Africa", "south africans?|afrique du sud|sud[- ]africain(?:e)?s?|johannesburg|cape town|pretoria|durban"],
  ug: ["Uganda", "ugandans?|ouganda|ougandais(?:e)?s?|kampala"],
  tz: ["Tanzania", "tanzanians?|tanzanie|tanzanien(?:ne)?s?|dar es salaam|zanzibar"],
  dz: ["Algeria", "algerians?|alg[eé]rie|alg[eé]rien(?:ne)?s?"], ao: ["Angola", "angolans?|angolais(?:e)?s?"],
  bj: ["Benin", "beninese|b[eé]ninois(?:e)?s?|cotonou"], bw: ["Botswana", "batswana|motswana|gaborone"],
  bf: ["Burkina Faso", "burkinab[eéè]s?|ouagadougou"], bi: ["Burundi", "burundians?|burundais(?:e)?s?|bujumbura"],
  cv: ["Cabo Verde", "cape verde|cape verdeans?|cap[- ]vert"],
  cm: ["Cameroon", "cameroonians?|cameroun|camerounais(?:e)?s?|yaound[eé]|douala"],
  cf: ["the Central African Republic", "central african republic|r[eé]publique centrafricaine|centrafrique|bangui"],
  td: ["Chad", "chadians?|tchad|tchadien(?:ne)?s?"],
  km: ["Comoros", "comorians?|comores|comorien(?:ne)?s?"], cg: ["Congo", "congolese|congolais(?:e)?s?|brazzaville"],
  cd: [
    "the Democratic Republic of the Congo",
    "democratic republic of (?:the )?congo|r[eé]publique d[eé]mocratique du congo|DRC|RDC|kinshasa",
  ],
  ci: ["Côte d'Ivoire", "c[oô]te d['’]ivoire|ivory coast|ivorians?|ivoirien(?:ne)?s?|abidjan"],
  dj: ["Djibouti", "djiboutians?|djiboutien(?:ne)?s?"], eg: ["Egypt", "egyptians?|[eé]gypte|[eé]gyptien(?:ne)?s?|cairo"],
  gq: ["Equatorial Guinea", "equatorial guineans?|guin[eé]e [eé]quatoriale|malabo"],
  er: ["Eritrea", "eritreans?|[eé]rythr[eé]e|asmara"],
  sz: ["Eswatini", "swaziland|swazis?|emaswati"], et: ["Ethiopia", "ethiopians?|[eé]thiopie|[eé]thiopien(?:ne)?s?|addis ababa"],
  ga: ["Gabon", "gabonese|gabonais(?:e)?s?|libreville"], gm: ["The Gambia", "gambia|gambians?|gambie|gambien(?:ne)?s?|banjul"],
  gn: ["Guinea", "guineans?|guin[eé]e|guin[eé]en(?:ne)?s?|conakry"],
  gw: ["Guinea-Bissau", "guinea[- ]bissau|bissau[- ]guineans?|guin[eé]e[- ]bissau"],
  ls: ["Lesotho", "basotho|mosotho|maseru"], lr: ["Liberia", "lib[eé]ria|liberians?|lib[eé]rien(?:ne)?s?|monrovia"],
  ly: ["Libya", "libyans?|libye|libyen(?:ne)?s?"], mg: ["Madagascar", "malagasy|malgaches?|antananarivo"],
  mw: ["Malawi", "malawians?|lilongwe"], ml: ["Mali", "malians?|malien(?:ne)?s?|bamako"],
  mr: ["Mauritania", "mauritanians?|mauritanie|mauritanien(?:ne)?s?|nouakchott"], mu: ["Mauritius", "mauritians?|mauricien(?:ne)?s?"],
  ma: ["Morocco", "moroccans?|maroc|marocain(?:e)?s?|rabat"], mz: ["Mozambique", "mozambicans?|mozambicain(?:e)?s?|maputo"],
  na: ["Namibia", "namibians?|namibie|namibien(?:ne)?s?|windhoek"], ne: ["Niger", "nig[eé]rien(?:ne)?s?|niamey"],
  st: ["São Tomé and Príncipe", "s[aã]o tom[eé]"], sn: ["Senegal", "s[eé]n[eé]gal|senegalese|s[eé]n[eé]galais(?:e)?s?|dakar"],
  sc: ["Seychelles", "seychellois(?:e)?s?"], sl: ["Sierra Leone", "sierra leoneans?|freetown"],
  so: ["Somalia", "somalis?|somalie|somalien(?:ne)?s?|mogadishu"],
  ss: ["South Sudan", "south sudanese|soudan du sud|sud[- ]soudanais(?:e)?s?|juba"],
  sd: ["Sudan", "sudanese|soudan|soudanais(?:e)?s?|khartoum"], tg: ["Togo", "togolese|togolais(?:e)?s?|lom[eé]"],
  tn: ["Tunisia", "tunisians?|tunisie|tunisien(?:ne)?s?|tunis"], zm: ["Zambia", "zambians?|zambie|zambien(?:ne)?s?|lusaka"],
  zw: ["Zimbabwe", "zimbabweans?|zimbabw[eé]en(?:ne)?s?|harare"],
};
// Longest words first, so "South Sudan" is not Sudan, "Niger Delta" not Niger, "Benin City" not Benin.
const NAMED = Object.entries(AFRICA)
  .flatMap(([id, [name, words]]) => [name, ...words.split(/\|(?![^(]*\))/)].map((word) => [id, word]))
  .sort((a, b) => b[1].length - a[1].length)
  .map(([id, word]) => [id, new RegExp(`(?<![\\p{L}\\p{N}])${word}(?![\\p{L}\\p{N}])`, "giu")]);

export function countriesNamed(question) {
  let rest = String(question || "");
  const named = new Set();
  for (const [id, words] of NAMED) {
    rest = rest.replace(words, () => {
      named.add(id);
      return " · ";
    });
  }
  return [...named];
}

// Which countries to search: those the question names and the site lists, or else, where it names none
// at all, the first listed. None where it names only countries the site does not list. One search per
// country keeps each question within Open Alvary's limits for one connection.
export function countriesForQuestion(question, jurisdictions) {
  const named = countriesNamed(question);
  return named.length ? jurisdictions.filter((j) => named.includes(j)) : jurisdictions.slice(0, 1);
}

const countryNames = (ids, join) => {
  const names = ids.map((id) => AFRICA[id]?.[0] || id.toUpperCase());
  return names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} ${join} ${names.at(-1)}`;
};

// What the visitor is told of the countries searched: nothing where the question named them all.
export function scopeNote(question, jurisdictions) {
  if (!jurisdictions.length) return "";
  const named = countriesNamed(question);
  const searched = countriesForQuestion(question, jurisdictions);
  const missing = named.filter((id) => !jurisdictions.includes(id));
  if (!searched.length) {
    return `Ask AI can search the laws of ${countryNames(jurisdictions, "and")} only, so it did not look for an answer about ${countryNames(missing, "or")}. Other countries' laws may be in the catalogue: try Explore.`;
  }
  if (missing.length) return `This searched the laws of ${countryNames(searched, "and")} only, not ${countryNames(missing, "or")}.`;
  const others = jurisdictions.filter((id) => !searched.includes(id));
  if (named.length || !others.length) return "";
  return `This searched the laws of ${countryNames(searched, "and")}. For ${countryNames(others, "or")}, name the country in your question.`;
}

// Whose law a record is, from its ID: Open Alvary's IDs begin with the record's jurisdiction, such as
// gh-act-… for Ghana. A regional or international record (ecowas-…, aa-…) names no country here.
export function countryOfSource(sourceId) {
  const code = /^([a-z]{2})-/.exec(String(sourceId || ""))?.[1];
  return code && AFRICA[code] ? code : null;
}

// Whose law a checked section is, from its signed receipt: a country's code, or null for a regional or
// international text and for one whose country cannot be told. Where the check named a jurisdiction, Open
// Alvary's own finding decides: "national" says the section is that country's law, and a regional or
// treaty relation says it is no single country's. The jurisdiction asked for is never taken as the
// section's country on its own word, and the question's country never is. Otherwise the ID's prefix.
export function countryOfReceipt(receipt) {
  const relation = String(receipt?.findings?.applicability?.relation || "");
  const asked = /^[a-z]{2}(?=-|$)/.exec(String(receipt?.claim?.jurisdiction || "").toLowerCase())?.[0];
  if (relation === "national" && asked && AFRICA[asked]) return asked;
  if (/^(?:regional|treaty)_/.test(relation) || relation === "non_binding") return null;
  return countryOfSource(receipt?.part?.source_id);
}

// For an answer by the visitor's own AI, which may search any country's law: whose law the quotes found
// are from, said under every such answer, so a question about a country this page does not recognise
// (a town, a misspelling) still shows the country checked. Only a quote that was found counts: one not
// found proves nothing about a country. Each country the question names with no quote found in its law
// is a warning, even where another country it names has one. A country it did not name is shown and
// is not a fault by itself (a question may compare). A regional or international text is named apart
// and stands for no country. Each part is { country: a code or null, found }.
export function checkedLawNote(question, parts) {
  const found = (parts || []).filter((part) => part?.found);
  if (!found.length) return { text: "", tone: "" };
  const countries = [...new Set(found.map((part) => part.country).filter((id) => AFRICA[id]))];
  const from = [];
  if (countries.length) from.push(`the law of ${countryNames(countries, "and")}`);
  if (found.some((part) => !AFRICA[part.country])) from.push("a regional or international text");
  const quotes = found.length === 1 ? "The quote found is" : "The quotes found are";
  const text = `${quotes} from ${from.join(", and from ")}.`;
  const missing = countriesNamed(question).filter((id) => !countries.includes(id));
  if (!missing.length) return { text, tone: "" };
  return { text: `${text} No quote was found in the law of ${countryNames(missing, "or")}.`, tone: "amber" };
}

const FOUND = new Set(["exact", "normalised", "with_omissions"]);

// A small model sometimes marks an answer covered and then says itself that its section does not
// address the question. Such an answer is a stretch, and is treated as not covered.
const SAYS_NOT_COVERED = /\b(?:does|do|did)\s*(?:not|n['’]t)\s+(?:specifically\s+|directly\s+|explicitly\s+)?(?:address|answer|cover|deal\s+with|apply\s+to|mention)\b/i;
export function stretched(answer) {
  return Boolean(answer?.covered && SAYS_NOT_COVERED.test(String(answer.answer || "")));
}

const NOT_ANSWERED = "The published sections found do not answer this question.";

// A second, narrower question to the model once it has answered: do the words it quoted answer the
// question, on the same subject and situation? A small model judges that one point better than it
// keeps to it while writing.
export const FIT_SCHEMA = {
  type: "object",
  required: ["answers"],
  additionalProperties: false,
  properties: { answers: { type: "boolean" } },
};

export function fitPrompt(question, quotes) {
  const listed = quotes.map((q) => `${q.section.citation}: ${q.quote.replace(/\s+/g, " ")}`).join("\n\n");
  return `Decide whether words from a published law directly answer a person's question.

They answer it only if they are about the same subject and the same situation as the question. Words about a related but different matter (another kind of person, body, act or transaction than the one asked about) do not answer it, even if they share some words. Words that only suggest or imply an answer do not answer it.

Words from the law:
${listed}

Question: ${question}

Set "answers" to true or false.`;
}

// Covered only with a quotation from the sections, no word that it does not answer the question, and
// the model's own judgement that the quoted words answer it. If that judgement cannot be made, the
// answer stands: its quotations are still checked.
async function settle(answer, sections, { question, judge }) {
  if (!answer?.covered) return answer;
  const notAnswered = { ...answer, covered: false, quotes: [], answer: NOT_ANSWERED };
  if (stretched(answer)) return notAnswered;
  const quotes = quotesToCheck(answer, sections);
  if (!quotes.length) return { ...answer, covered: false };
  try {
    const verdict = await judge(fitPrompt(question, quotes));
    if (verdict && verdict.answers === false) return notAnswered;
  } catch {
    // Keep the answer.
  }
  return answer;
}

// Asked to say whose law it uses, a small model sometimes puts the country on a line by itself
// ("Nigeria"). Such a line is folded into a sentence, or dropped when the answer already names the
// country; the answer's lines become one paragraph.
const COUNTRY_LINE = new RegExp(`^(?:country\\s*:\\s*)?(${Object.values(COUNTRIES).join("|")})[.:]?$`, "i");
export function tidyAnswer(text) {
  const kept = [];
  const named = [];
  for (const line of String(text || "").split(/\n+/).map((l) => l.trim()).filter(Boolean)) {
    const country = line.match(COUNTRY_LINE);
    if (country) named.push(Object.values(COUNTRIES).find((c) => c.toLowerCase() === country[1].toLowerCase()));
    else kept.push(line);
  }
  let out = kept.join(" ");
  for (const country of new Set(named)) {
    if (!new RegExp(`\\b${country}`, "i").test(out)) out += `${out ? " " : ""}This is the law of ${country}.`;
  }
  return out;
}

// The chat's text: the answer and the words it relies on. The page draws a receipt for each
// check itself, so found or not found is not repeated here.
// Who wrote the answer: Gemini Nano on this computer, or (for the page's preset examples on a
// computer without it) Gemini in Google's cloud.
const BY = {
  device: "Answered on this computer by Gemini Nano, a small model.",
  cloud: "Answered by Gemini in Google's cloud, as a free example, because this computer cannot run Gemini Nano.",
};

export function replyText({ answer, checked, where = "device" }) {
  const lines = [String(answer?.answer || "").trim()];
  for (const c of checked) lines.push("", `${c.section.citation}: “${c.quote.replace(/\s+/g, " ")}”`);
  if (answer && !answer.covered) {
    lines.push("", "Try naming the law or the country, or use Check a quote with a section you know.");
  }
  lines.push("", checked.length
    ? `${BY[where] || BY.device} Each quotation above was checked against the published law.`
    : BY[where] || BY.device);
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
export async function runDeviceTurn({ mcp, model, question, parentSpan, onStatus, step, notify, wait, jurisdictions = [], language = "en", where = "device" }) {
  // The model's steps are named for where it runs, so the page says "on this computer" only when true.
  const steps = where === "cloud"
    ? { answer: "gemini_cloud_answer", fit: "gemini_cloud_fit_check", words: "gemini_cloud_search_words" }
    : { answer: "gemini_nano_on_this_computer", fit: "gemini_nano_fit_check", words: "gemini_nano_search_words" };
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
  const note = scopeNote(question, jurisdictions);
  const scopes = jurisdictions.length ? countriesForQuestion(question, jurisdictions).map((j) => [j]) : [null];
  // Only countries the site does not search: say so, with no search and no model.
  if (!scopes.length) return { text: note, sections: [], answer: null, checked: [] };
  const search = async (query) => {
    const lists = [];
    for (const scope of scopes) {
      const args = { query, language, max_units: SEARCH_UNITS };
      if (scope) args.jurisdictions = scope;
      const evidence = await tool("retrieve_evidence", args);
      lists.push(sectionsFromEvidence(evidence));
    }
    return mergeByCountry(lists);
  };
  const explain = (sections) => run(steps.answer, () => model.generateJson(answerPrompt(question, sections), ANSWER_SCHEMA));
  const judge = (prompt) => run(steps.fit, () => model.generateJson(prompt, FIT_SCHEMA));

  // First the question as asked: the search matches its words.
  onStatus?.("Searching the published laws…");
  let sections = await search(question);
  onStatus?.(where === "cloud" ? "Writing a plain answer with Gemini in the cloud…" : "Writing a plain answer on this computer…");
  let answer = await settle(await explain(sections), sections, { question, judge });

  // If those sections do not answer it, once more with the words a law would use.
  if (!answer?.covered) {
    let words = "";
    try {
      words = (await run(steps.words, () => model.generateJson(searchWordsPrompt(question), SEARCH_WORDS_SCHEMA)))?.words || "";
    } catch {
      // Keep the first answer.
    }
    if (words.trim()) {
      const more = await search(searchQuery(question, words));
      const fresh = more.filter((m) => !sections.some((s) => s.anchor_id === m.anchor_id));
      if (fresh.length) {
        const second = await settle(await explain(more), more, { question, judge });
        if (second?.covered) {
          sections = more;
          answer = second;
        }
      }
    }
  }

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
  // Nothing the model says about the law is shown unless a quotation of it was checked.
  if (answer && !answer.covered) answer = { ...answer, answer: NOT_ANSWERED, quotes: [] };
  else if (answer) answer = { ...answer, answer: tidyAnswer(answer.answer) };
  const text = replyText({ answer, checked, where });
  return { text: note ? `${text}\n\n${note}` : text, sections, answer, checked };
}
